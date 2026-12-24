"""Coverage gap tests for the Plaid and chained SimpleFIN providers."""

from __future__ import annotations

import json

import httpx
import pytest

from openbanksync.providers import PlaidClient, PlaidProvider, ProviderError, SimpleFinProvider
from openbanksync.providers.simplefin_remote import _prefix_snapshot, _split_access_url
from openbanksync.store import Store

from .test_simplefin_remote import _payload, make_transport


def _plaid_provider(handler):
    client = PlaidClient("cid", "sec", "sandbox", transport=httpx.MockTransport(handler))
    return PlaidProvider(client=client)


def test_plaid_modified_and_duplicate_transactions(tmp_path):
    store = Store(tmp_path / "plaid-modified.db")
    store.add_plaid_item("item_1", "access-1", "plaid_item_1", "ins_1", "Test Bank")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/accounts/get":
            return httpx.Response(
                200,
                json={
                    "accounts": [
                        {
                            "account_id": "acc1",
                            "name": "Chequing",
                            "type": "depository",
                            "subtype": "checking",
                            "balances": {"current": 10.0, "available": 10.0, "iso_currency_code": "CAD"},
                        }
                    ]
                },
            )
        if request.url.path == "/transactions/sync":
            return httpx.Response(
                200,
                json={
                    "added": [
                        {
                            "transaction_id": "tx1",
                            "account_id": "acc1",
                            "amount": 5.0,
                            "date": "2026-12-01",
                            "name": "ADDED",
                            "pending": False,
                        }
                    ],
                    "modified": [
                        {
                            "transaction_id": "tx1",
                            "account_id": "acc1",
                            "amount": 9.0,
                            "date": "2026-12-01",
                            "name": "MODIFIED DUPLICATE",
                            "pending": False,
                        },
                        {
                            "transaction_id": "tx2",
                            "account_id": "acc1",
                            "amount": 3.0,
                            "date": "2026-12-02",
                            "name": "MODIFIED ONLY",
                            "pending": False,
                        },
                    ],
                    "removed": [],
                    "has_more": False,
                    "next_cursor": "cursor-1",
                },
            )
        return httpx.Response(404, json={"error_code": "NOT_FOUND", "error_message": "unknown path"})

    counts = _plaid_provider(handler).sync(store)
    assert counts["accounts"] == 1
    assert counts["transactions"] == 2
    assert store.get_transaction("plaid_tx1")["description"] == "ADDED"
    assert store.get_transaction("plaid_tx2")["description"] == "MODIFIED ONLY"
    assert store.get_plaid_item("item_1")["cursor"] == "cursor-1"


def test_plaid_unconfigured_exchange_and_remove_swallows_plaid_error(tmp_path):
    store = Store(tmp_path / "plaid-errors.db")
    unconfigured = PlaidProvider(client=PlaidClient("", "", "sandbox"))
    assert unconfigured.configured is False
    with pytest.raises(ProviderError, match="not configured"):
        unconfigured.exchange_and_store(store, "public-token")

    store.add_plaid_item("item_1", "access-1", "plaid_item_1", "ins_1", "Test Bank")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error_code": "INTERNAL_SERVER_ERROR", "error_message": "boom"})

    provider = _plaid_provider(handler)
    assert provider.remove_item(store, "item_1") is True
    assert store.get_plaid_item("item_1") is None
    assert store.get_connection("plaid_item_1") is None


def test_simplefin_split_access_url_with_explicit_port():
    base, auth = _split_access_url("https://user:pass@bridge.test:8443/simplefin/")
    assert base == "https://bridge.test:8443/simplefin"
    assert auth == ("user", "pass")


def test_simplefin_fetch_combines_sources_and_prefixes():
    store = Store(":memory:")
    store.add_simplefin_source("Bridge", "https://user:pass@bridge.test/simplefin")
    transport, _seen = make_transport()
    payload = SimpleFinProvider(transport=transport).fetch(store)
    assert len(payload["accounts"]) == 1
    assert payload["accounts"][0]["id"] == "sfin1_a1"
    assert any(conn["conn_id"] == "sfin1_c2" for conn in payload["connections"])


def test_simplefin_reauth_loop_skips_other_providers(tmp_path):
    store = Store(tmp_path / "sfin-mixed.db")
    store.upsert_snapshot({"connections": [{"conn_id": "manual_conn", "name": "Manual"}], "accounts": []})
    store.add_simplefin_source("Bridge", "https://user:pass@bridge.test/simplefin")
    SimpleFinProvider(transport=make_transport()[0]).sync(store)
    with pytest.raises(ProviderError, match="failed for all sources"):
        SimpleFinProvider(transport=make_transport(status=403)[0]).sync(store)
    assert store.get_connection("manual_conn")["status"] == "good"
    assert store.get_connection("sfin1_c1")["status"] == "requires_reauth"


def test_prefix_snapshot_ignores_non_auth_errors_and_known_auth_connection():
    payload = {
        "connections": [{"conn_id": "c1", "name": "Bank"}],
        "accounts": [],
        "errlist": [
            "not-a-dict",
            {"code": "other", "conn_id": "c1"},
            {"code": "con.auth", "conn_id": "c1"},
        ],
    }
    out = _prefix_snapshot(payload, 7, "label")
    assert len(out["connections"]) == 1
    assert out["connections"][0]["conn_id"] == "sfin7_c1"
    assert out["connections"][0]["status"] == "requires_reauth"
    assert json.dumps(out)


def test_prefix_snapshot_unknown_connection_without_accounts():
    payload = {
        "connections": [{"conn_id": "c1", "name": "Bank"}],
        "accounts": [],
        "errlist": [{"code": "con.auth", "conn_id": "missing"}],
    }
    out = _prefix_snapshot(payload, 3, None)
    assert {conn["conn_id"] for conn in out["connections"]} == {"sfin3_c1", "sfin3_missing"}
    assert out["connections"][1]["status"] == "requires_reauth"
    assert out["accounts"] == []
    assert _payload()["accounts"][0]["id"] == "a1"
