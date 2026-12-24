"""Sync runner tests: history, enrichments, webhooks, partial failures, sync_all."""

from __future__ import annotations

import json

import httpx
import pytest

from openbanksync.providers import ProviderError
from openbanksync.store import Store
from openbanksync.sync import get_provider, provider_configured, sync_all, sync_and_record, sync_provider

from .conftest import SEED


def test_unknown_provider(tmp_path):
    store = Store(tmp_path / "s.db")
    with pytest.raises(KeyError, match="unknown provider"):
        get_provider("nope")
    assert provider_configured(store, "file") is True
    assert provider_configured(store, "plaid") is False
    assert provider_configured(store, "simplefin") is False
    assert provider_configured(store, "other") is False


def test_sync_and_record_records_and_enriches_and_fires_webhook(tmp_path):
    store = Store(tmp_path / "s.db")
    store.create_rule("coffee", {"description_contains": "coffee"}, {"set_category": "Cafe"})
    store.create_webhook("hook", "https://hook.test/sync", "sec", ["sync.completed"])
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    result = sync_and_record(store, "file", transport=httpx.MockTransport(handler), path=str(SEED))
    assert result["status"] == "ok"
    assert result["synced"] == {"connections": 1, "accounts": 2, "transactions": 4}
    assert result["enrichments"]["rules_matched"] == 1
    assert result["webhooks"] == {"delivered": 1, "failed": 0}
    assert store.get_transaction("demo_tx_1")["category"] == "Cafe"
    runs = store.list_sync_runs()
    assert runs[0]["id"] == result["run_id"]
    assert runs[0]["status"] == "ok"
    assert runs[0]["counts"]["accounts"] == 2
    assert len(seen) == 1
    payload = json.loads(seen[0].content)
    assert payload["event"] == "sync.completed"
    assert payload["data"]["provider"] == "file"


def test_sync_and_record_error_records_failed_run(tmp_path):
    store = Store(tmp_path / "s.db")
    store.create_webhook("hook", "https://hook.test/sync", None, ["sync.failed"])
    seen: list[httpx.Request] = []
    with pytest.raises(ProviderError):
        sync_and_record(
            store,
            "file",
            transport=httpx.MockTransport(lambda r: (seen.append(r) or httpx.Response(200))),
            path=str(tmp_path / "missing.json"),
        )
    run = store.list_sync_runs()[0]
    assert run["status"] == "error"
    assert "File provider needs" in run["error"]
    assert json.loads(seen[0].content)["event"] == "sync.failed"


def test_sync_low_level_file_provider(tmp_path):
    store = Store(tmp_path / "s.db")
    counts = sync_provider(store, "file", path=str(SEED))
    assert counts["accounts"] == 2


def make_plaid_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content or b"{}")
        if path == "/accounts/get":
            if body.get("access_token") == "access-bad":
                return httpx.Response(400, json={"error_code": "ITEM_LOGIN_REQUIRED", "error_message": "login"})
            return httpx.Response(
                200,
                json={
                    "accounts": [
                        {
                            "account_id": "acc1",
                            "name": "Cheque",
                            "type": "depository",
                            "subtype": "checking",
                            "balances": {"current": 5.0, "available": 5.0, "iso_currency_code": "CAD"},
                        }
                    ]
                },
            )
        if path == "/transactions/sync":
            return httpx.Response(200, json={"added": [], "modified": [], "removed": [], "has_more": False, "next_cursor": "c"})
        return httpx.Response(404, json={"error_code": "NOT_FOUND", "error_message": "nope"})

    return httpx.MockTransport(handler)


def test_sync_partial_failure_across_plaid_items(tmp_path, monkeypatch):
    monkeypatch.setenv("PLAID_CLIENT_ID", "cid")
    monkeypatch.setenv("PLAID_SECRET", "sec")
    store = Store(tmp_path / "s.db")
    store.add_plaid_item("item_bad", "access-bad", "plaid_item_bad", "ins_bad", "Bad Bank")
    store.add_plaid_item("item_good", "access-good", "plaid_item_good", "ins_good", "Good Bank")
    result = sync_and_record(store, "plaid", transport=make_plaid_transport())
    assert result["status"] == "partial"
    assert result["synced"]["errors"] == 1
    assert result["synced"]["accounts"] == 1
    assert store.get_connection("plaid_item_bad")["status"] == "requires_reauth"
    assert store.get_connection("plaid_item_good")["status"] == "good"
    assert store.list_sync_runs()[0]["status"] == "partial"


def test_sync_all_runs_configured_providers(tmp_path, monkeypatch):
    store = Store(tmp_path / "s.db")
    assert sync_all(store) == {}
    store.add_simplefin_source("bridge", "https://u:p@bridge.test/simplefin")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/simplefin/accounts":
            return httpx.Response(404)
        return httpx.Response(
            200,
            json={
                "connections": [{"conn_id": "c1", "name": "Bank"}],
                "accounts": [{"id": "a1", "conn_id": "c1", "name": "Cheque", "currency": "CAD", "balance": "1", "transactions": []}],
            },
        )

    results = sync_all(store, transport=httpx.MockTransport(handler))
    assert results["simplefin"]["status"] == "ok"
    assert results["simplefin"]["synced"]["accounts"] == 1


def test_sync_all_contains_provider_failure(tmp_path, monkeypatch):
    store = Store(tmp_path / "s.db")
    store.add_simplefin_source("bridge", "https://u:p@bridge.test/simplefin")

    def off(request):
        raise httpx.ConnectError("down")

    results = sync_all(store, transport=httpx.MockTransport(off))
    assert results["simplefin"]["status"] == "error"
    assert store.list_sync_runs()[0]["status"] == "error"
