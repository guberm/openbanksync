"""Plaid provider tests using an httpx MockTransport (no network)."""

from __future__ import annotations

import json

import httpx
import pytest

from openbanksync.providers import PlaidClient, PlaidError, PlaidProvider, ProviderError
from openbanksync.providers.plaid import _simplefin_amount, _ts
from openbanksync.store import Store, now


def _response(data: dict, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=data)


def make_handler(state: dict | None = None):
    state = state if state is not None else {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content or b"{}")
        assert body["client_id"] == "cid"
        assert body["secret"] == "sec"
        state.setdefault("calls", []).append((path, body))
        if path == "/link/token/create":
            return _response({"link_token": "link-update" if "access_token" in body else "link-sandbox"})
        if path == "/item/public_token/exchange":
            return _response({"access_token": "access-1", "item_id": "item_1"})
        if path == "/item/get":
            if state.get("item_get_fails"):
                return _response({"error_code": "INTERNAL_SERVER_ERROR", "error_message": "boom"}, 500)
            return _response({"item": {"item_id": "item_1", "institution_id": "ins_1"}})
        if path == "/institutions/get_by_id":
            if state.get("inst_get_fails"):
                return _response({"error_code": "INSTITUTION_NOT_FOUND", "error_message": "nope"}, 400)
            return _response({"institution": {"institution_id": "ins_1", "name": "Test Bank"}})
        if path == "/institutions/search":
            return _response(
                {"institutions": [{"institution_id": "ins_1", "name": "Test Bank", "country_codes": ["CA"], "url": "https://t.bank"}]}
            )
        if path == "/accounts/get":
            if state.get("reauth"):
                return _response({"error_code": "ITEM_LOGIN_REQUIRED", "error_message": "login required"}, 400)
            return _response(
                {
                    "accounts": [
                        {
                            "account_id": "acc1",
                            "name": "Chequing",
                            "mask": "1111",
                            "type": "depository",
                            "subtype": "checking",
                            "balances": {"available": 100.0, "current": 120.5, "iso_currency_code": "CAD"},
                        },
                        {
                            "account_id": "acc2",
                            "name": "Savings",
                            "type": "depository",
                            "subtype": "savings",
                            "balances": {"available": None, "current": None, "unofficial_currency_code": "USD"},
                        },
                    ]
                }
            )
        if path == "/transactions/sync":
            cursor = body.get("cursor")
            state.setdefault("cursors", []).append(cursor)
            if not cursor:
                return _response(
                    {
                        "added": [
                            {
                                "transaction_id": "tx1",
                                "account_id": "acc1",
                                "amount": 12.34,
                                "date": "2026-12-01",
                                "authorized_date": "2026-11-30",
                                "name": "COFFEE SHOP",
                                "merchant_name": "Coffee Shop",
                                "pending": False,
                            },
                            {
                                "transaction_id": "tx2",
                                "account_id": "acc1",
                                "amount": -100.0,
                                "date": "2026-12-02",
                                "name": "REFUND",
                                "pending": True,
                            },
                        ],
                        "modified": [],
                        "removed": [{"transaction_id": "tx_old"}],
                        "has_more": True,
                        "next_cursor": "c1",
                    }
                )
            if cursor == "c1":
                return _response(
                    {
                        "added": [
                            {
                                "transaction_id": "tx3",
                                "account_id": "acc1",
                                "amount": 50.0,
                                "date": "2026-12-03",
                                "name": "GROCER",
                                "pending": False,
                            }
                        ],
                        "modified": [],
                        "removed": [],
                        "has_more": False,
                        "next_cursor": "c2",
                    }
                )
            return _response({"added": [], "modified": [], "removed": [], "has_more": False, "next_cursor": cursor})
        if path == "/item/remove":
            return _response({"removed": True})
        return _response({"error_code": "NOT_FOUND", "error_message": "unknown path"}, 404)

    return handler


def make_provider():
    client = PlaidClient("cid", "sec", "sandbox", transport=httpx.MockTransport(make_handler()))
    return PlaidProvider(client=client)


def test_client_link_tokens_and_lookup():
    client = PlaidClient("cid", "sec", "sandbox", transport=httpx.MockTransport(make_handler()))
    assert client.create_link_token() == "link-sandbox"
    assert client.create_update_link_token("access-1") == "link-update"
    assert client.institutions_search("test")[0]["institution_id"] == "ins_1"
    assert client.institution_get("ins_1")["name"] == "Test Bank"
    assert client.item_get("access-1")["institution_id"] == "ins_1"
    assert client.exchange_public_token("public-1")["access_token"] == "access-1"


def test_bad_credentials_error():
    def handler(request):
        return _response({"error_code": "INVALID_API_KEYS", "error_message": "bad keys"}, 400)

    client = PlaidClient("cid", "sec", "sandbox", transport=httpx.MockTransport(handler))
    with pytest.raises(PlaidError, match="INVALID_API_KEYS"):
        client.accounts_get("access-1")


def test_client_network_error_and_non_json_error():
    def boom(request):
        raise httpx.ConnectError("offline")

    client = PlaidClient("cid", "sec", "sandbox", transport=httpx.MockTransport(boom))
    with pytest.raises(PlaidError, match="request failed"):
        client.create_link_token()

    def text_error(request):
        return httpx.Response(500, text="<html>down</html>")

    client404 = PlaidClient("cid", "sec", "sandbox", transport=httpx.MockTransport(text_error))
    with pytest.raises(PlaidError, match="500"):
        client404.create_link_token()


def test_exchange_and_store(tmp_path):
    store = Store(tmp_path / "plaid.db")
    provider = make_provider()
    created = provider.exchange_and_store(store, "public-sandbox")
    assert created == {"item_id": "item_1", "connection_id": "plaid_item_1"}
    item = store.get_plaid_item("item_1")
    assert item["institution_name"] == "Test Bank"
    assert item["access_token"] == "access-1"
    connection = store.get_connection("plaid_item_1")
    assert connection["provider"] == "plaid"
    assert connection["name"] == "Test Bank"


def test_exchange_fallbacks_without_item_and_institution(tmp_path):
    store = Store(tmp_path / "plaid.db")
    client = PlaidClient(
        "cid", "sec", "sandbox", transport=httpx.MockTransport(make_handler({"item_get_fails": True, "inst_get_fails": True}))
    )
    provider = PlaidProvider(client=client)
    created = provider.exchange_and_store(store, "public", institution_id="ins_1")
    assert store.get_plaid_item(created["item_id"])["institution_name"] == "ins_1"

    created2 = provider.exchange_and_store(store, "public")
    assert store.get_plaid_item(created2["item_id"])["institution_name"] == "Plaid item"


def test_sync_balances_transactions_and_cursor(tmp_path):
    store = Store(tmp_path / "plaid.db")
    store.upsert_snapshot(
        {
            "connections": [{"conn_id": "plaid_item_1", "name": "Test Bank"}],
            "accounts": [
                {
                    "id": "plaid_acc1",
                    "conn_id": "plaid_item_1",
                    "name": "Old",
                    "balance": "1",
                    "transactions": [
                        {"id": "plaid_tx_old", "amount": "-1.00", "description": "OLD", "transacted_at": 1, "posted": 1}
                    ],
                }
            ],
        }
    )
    state: dict = {}
    client = PlaidClient("cid", "sec", "sandbox", transport=httpx.MockTransport(make_handler(state)))
    provider = PlaidProvider(client=client)
    provider.exchange_and_store(store, "public")
    counts = provider.sync(store)
    assert counts["accounts"] == 2
    assert counts["transactions"] == 3
    assert counts["removed"] == 1
    assert counts["errors"] == 0
    assert state["cursors"] == [None, "c1"]

    accounts = {a["id"]: a for a in store.list_accounts()}
    assert accounts["plaid_acc1"]["balance"] == "120.50"
    assert accounts["plaid_acc1"]["available_balance"] == "100.00"
    assert accounts["plaid_acc1"]["currency"] == "CAD"
    assert accounts["plaid_acc1"]["account_type"] == "checking"
    assert accounts["plaid_acc1"]["mask"] == "1111"
    assert accounts["plaid_acc2"]["balance"] == "0"
    assert accounts["plaid_acc2"]["currency"] == "USD"

    txs = {t["id"]: t for t in store.list_transactions(["plaid_acc1"], include_pending=True)}
    assert "plaid_tx_old" not in txs
    assert txs["plaid_tx1"]["amount"] == "-12.34"
    assert txs["plaid_tx1"]["payee"] == "Coffee Shop"
    assert txs["plaid_tx1"]["posted"] == _ts("2026-12-01")
    assert txs["plaid_tx1"]["transacted_at"] == _ts("2026-11-30")
    assert txs["plaid_tx2"]["amount"] == "100.00"
    assert txs["plaid_tx2"]["pending"] == 1
    assert txs["plaid_tx2"]["posted"] == 0
    assert txs["plaid_tx3"]["amount"] == "-50.00"

    item = store.get_plaid_item("item_1")
    assert item["cursor"] == "c2"
    assert item["status"] == "good"
    assert store.get_connection("plaid_item_1")["last_sync_at"] is not None

    counts2 = provider.sync(store)
    assert counts2["transactions"] == 0
    assert state["cursors"][-1] == "c2"


def test_reauth_marks_connection(tmp_path):
    store = Store(tmp_path / "plaid.db")
    state = {"reauth": True}
    client = PlaidClient("cid", "sec", "sandbox", transport=httpx.MockTransport(make_handler(state)))
    provider = PlaidProvider(client=client)
    provider.exchange_and_store(store, "public")
    with pytest.raises(ProviderError, match="failed for all items"):
        provider.sync(store)
    assert store.get_plaid_item("item_1")["status"] == "requires_reauth"
    assert store.get_plaid_item("item_1")["error_code"] == "ITEM_LOGIN_REQUIRED"
    assert store.get_connection("plaid_item_1")["status"] == "requires_reauth"


def test_all_items_failing_raises(tmp_path):
    store = Store(tmp_path / "plaid.db")
    client = PlaidClient("cid", "sec", "sandbox", transport=httpx.MockTransport(make_handler({"reauth": True})))
    provider = PlaidProvider(client=client)
    provider.exchange_and_store(store, "public")
    with pytest.raises(ProviderError, match="failed for all items"):
        provider.sync(store)


def test_update_link_token_and_remove(tmp_path):
    store = Store(tmp_path / "plaid.db")
    provider = make_provider()
    provider.exchange_and_store(store, "public")
    assert provider.update_link_token(store, "item_1") == "link-update"
    with pytest.raises(KeyError):
        provider.update_link_token(store, "missing")
    assert provider.remove_item(store, "item_1") is True
    assert store.get_plaid_item("item_1") is None
    assert store.get_connection("plaid_item_1") is None
    assert provider.remove_item(store, "item_1") is False


def test_helpers():
    assert _simplefin_amount("2.5") == "-2.50"
    assert _simplefin_amount(-1) == "1.00"
    assert _simplefin_amount("not-a-number") == "0.00"
    assert _ts("2026-01-02") > 0
    assert _ts("bad") == 0
    assert _ts(None) == 0
    assert now() > 0
