"""SimpleFIN chaining provider tests with a mocked upstream server."""

from __future__ import annotations

import base64

import httpx
import pytest

from openbanksync.providers import ProviderError, SimpleFinProvider
from openbanksync.store import Store


def _payload(conn_ids=("c1",)):
    connections = [{"conn_id": cid, "name": f"Bank {cid}", "org_id": f"o_{cid}", "org_name": f"Bank {cid}"} for cid in conn_ids]
    return {
        "connections": connections,
        "accounts": [
            {
                "id": "a1",
                "conn_id": "c1",
                "name": "Chequing",
                "currency": "CAD",
                "balance": "10.00",
                "available-balance": "9.00",
                "org": {"id": "o_c1", "name": "Bank c1", "domain": "bank.test"},
                "transactions": [
                    {
                        "id": "t1",
                        "posted": 1000,
                        "transacted_at": 1000,
                        "amount": "-5.00",
                        "description": "COFFEE",
                        "payee": "Coffee",
                        "pending": False,
                    }
                ],
            }
        ],
        "errlist": [{"code": "con.auth", "msg": "needs attention", "conn_id": "c2"}],
    }


def make_transport(payload=None, status=200, auth_expected=("user", "pass")):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        expected = "Basic " + base64.b64encode(f"{auth_expected[0]}:{auth_expected[1]}".encode()).decode()
        if request.headers.get("authorization") != expected:
            return httpx.Response(401, json={"errors": ["Access denied"]})
        if request.url.path != "/simplefin/accounts":
            return httpx.Response(404)
        if status != 200:
            return httpx.Response(status, text="err")
        return httpx.Response(200, json=payload if payload is not None else _payload())

    return httpx.MockTransport(handler), seen


def test_source_sync_prefixes_ids_and_flags_reauth(tmp_path):
    store = Store(tmp_path / "sfin.db")
    source_id = store.add_simplefin_source("Bridge", "https://user:pass@bridge.test/simplefin")
    transport, seen = make_transport()
    counts = SimpleFinProvider(transport=transport).sync(store)
    assert counts == {"connections": 2, "accounts": 1, "transactions": 1, "errors": 0}
    assert seen[0].url.path == "/simplefin/accounts"
    assert seen[0].url.params["version"] == "2"
    accounts = store.list_accounts()
    assert accounts[0]["id"] == f"sfin{source_id}_a1"
    assert accounts[0]["connection_id"] == f"sfin{source_id}_c1"
    assert accounts[0]["balance"] == "10.00"
    txs = store.list_transactions([accounts[0]["id"]])
    assert txs[0]["id"] == f"sfin{source_id}_t1"
    conns = {c["id"]: c for c in store.list_connections()}
    assert conns[f"sfin{source_id}_c1"]["provider"] == "simplefin"
    assert conns[f"sfin{source_id}_c1"]["status"] == "good"
    assert conns[f"sfin{source_id}_c2"]["status"] == "requires_reauth"


def test_source_sync_preserves_upstream_errors(tmp_path):
    store = Store(tmp_path / "sfin.db")
    source_id = store.add_simplefin_source("Bridge", "https://user:pass@bridge.test/simplefin")
    payload = _payload(conn_ids=("c1", "c2"))
    payload["errlist"] = [
        {"code": "act.failed", "msg": "Data from Tangerine could not be read completely", "conn_id": "c2"},
        "ignored-non-dict-error",
    ]
    payload["errors"] = ["Data from Tangerine could not be read completely"]
    transport, _ = make_transport(payload=payload)
    provider = SimpleFinProvider(transport=transport)
    data = provider._fetch_source(store.list_simplefin_sources()[0])
    assert data["errors"] == payload["errors"]
    assert data["errlist"][0]["conn_id"] == f"sfin{source_id}_c2"
    assert data["errlist"][1] == "ignored-non-dict-error"
    provider.sync(store)
    conns = {c["id"]: c for c in store.list_connections()}
    assert conns[f"sfin{source_id}_c2"]["status"] == "error"


def test_source_sync_reauth_marks_existing_connection(tmp_path):
    store = Store(tmp_path / "sfin.db")
    source_id = store.add_simplefin_source("Bridge", "https://user:pass@bridge.test/simplefin")
    transport, _ = make_transport()
    SimpleFinProvider(transport=transport).sync(store)
    bad_transport, _ = make_transport(status=403)
    # Simulate the upstream rejecting the stored Access URL: provider raises and flags connections.
    with pytest.raises(ProviderError, match="failed for all sources"):
        SimpleFinProvider(transport=bad_transport).sync(store)
    assert store.get_connection(f"sfin{source_id}_c1")["status"] == "requires_reauth"


def test_source_without_sources_is_noop(tmp_path):
    store = Store(tmp_path / "sfin.db")
    assert SimpleFinProvider().sync(store) == {"connections": 0, "accounts": 0, "transactions": 0, "errors": 0}


def test_fetch_requires_store():
    with pytest.raises(ProviderError, match="sync\\(store\\)"):
        SimpleFinProvider().fetch()


def test_invalid_access_url(tmp_path):
    store = Store(tmp_path / "sfin.db")
    store.add_simplefin_source("bad", "not-a-url")
    with pytest.raises(ProviderError, match="failed for all sources"):
        SimpleFinProvider(transport=httpx.MockTransport(lambda r: httpx.Response(200))).sync(store)


def test_http_errors_and_bad_json(tmp_path):
    store = Store(tmp_path / "sfin.db")
    store.add_simplefin_source("x", "https://user:pass@bridge.test/simplefin")

    def network_error(request):
        raise httpx.ConnectError("offline")

    with pytest.raises(ProviderError, match="failed for all sources"):
        SimpleFinProvider(transport=httpx.MockTransport(network_error)).sync(store)

    with pytest.raises(ProviderError, match="failed for all sources"):
        SimpleFinProvider(transport=make_transport(status=500)[0]).sync(store)

    def not_json(request):
        return httpx.Response(200, text="hello")

    with pytest.raises(ProviderError, match="failed for all sources"):
        SimpleFinProvider(transport=httpx.MockTransport(not_json)).sync(store)


def test_auth_failure_message(tmp_path):
    store = Store(tmp_path / "sfin.db")
    store.add_simplefin_source("x", "https://user:pass@bridge.test/simplefin")
    transport, _ = make_transport(status=401)
    with pytest.raises(ProviderError, match="authentication failed"):
        SimpleFinProvider(transport=transport)._fetch_source(store.list_simplefin_sources()[0])
