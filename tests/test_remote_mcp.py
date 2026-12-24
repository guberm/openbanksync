"""Remote MCP (Streamable HTTP) tests: API keys, scopes, tools/list, tools/call."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from openbanksync import mcp_server
from openbanksync.store import Store

from .conftest import SEED

MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


def post_mcp(client: TestClient, body: dict, key: str | None = None, mode: str = "bearer"):
    headers = dict(MCP_HEADERS)
    if key:
        if mode == "bearer":
            headers["Authorization"] = f"Bearer {key}"
        else:
            headers["X-API-Key"] = key
    return client.post("/mcp", json=body, headers=headers)


def test_remote_mcp_requires_api_key(app):
    with TestClient(app) as client:
        resp = post_mcp(client, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert resp.status_code == 401
        assert resp.json()["error"] == "unauthorized"
        assert resp.headers["www-authenticate"] == "Bearer"
        bad = post_mcp(client, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, key="obs_key_bogus")
        assert bad.status_code == 401


def test_remote_mcp_read_key_list_and_call(app):
    key = app.state.store.create_api_key("reader", ["read"])["key"]
    with TestClient(app) as client:
        listed = post_mcp(client, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, key=key, mode="header")
        assert listed.status_code == 200
        names = [tool["name"] for tool in listed.json()["result"]["tools"]]
        assert {"list_accounts", "list_institutions", "get_sync_runs", "list_feeds"} <= set(names)

        call = post_mcp(
            client,
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_accounts", "arguments": {}}},
            key=key,
        )
        assert call.status_code == 200
        text = call.json()["result"]["content"][0]["text"]
        assert "demo_chequing" in text

        denied = post_mcp(
            client,
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "sync_now", "arguments": {}}},
            key=key,
        )
        assert denied.json()["result"]["isError"] is True

        denied_token = post_mcp(
            client,
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "create_setup_token", "arguments": {}}},
            key=key,
        )
        assert denied_token.json()["result"]["isError"] is True


def test_remote_mcp_write_scopes_and_admin(app):
    tokens_key = app.state.store.create_api_key("tokens", ["tokens"])["key"]
    admin_key = app.state.store.create_api_key("admin", ["admin"])["key"]
    with TestClient(app) as client:
        created = post_mcp(
            client,
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "create_setup_token", "arguments": {"label": "remote"}}},
            key=tokens_key,
            mode="header",
        )
        body = created.json()["result"]
        assert not body.get("isError")
        assert "setup_token" in body["content"][0]["text"]

        new_key = post_mcp(
            client,
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "create_api_key", "arguments": {"label": "from-admin", "scopes": ["read"]}},
            },
            key=admin_key,
        )
        assert "obs_key_" in new_key.json()["result"]["content"][0]["text"]

        sync_ok = post_mcp(
            client,
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {"name": "enrich_now", "arguments": {}},
            },
            key=admin_key,
        )
        assert not sync_ok.json()["result"].get("isError")


@pytest.fixture()
def seeded_env(tmp_path, monkeypatch):
    db = tmp_path / "mcp-tools.db"
    monkeypatch.setenv("OPENBANKSYNC_DB", str(db))
    monkeypatch.setenv("OPENBANKSYNC_PUBLIC_URL", "http://127.0.0.1:8787")
    store = Store(db)
    store.upsert_snapshot(json.loads(SEED.read_text()))
    store.close()
    return db


def test_mcp_tool_functions(seeded_env, tmp_path):
    call = mcp_server
    info = call.server_info()
    assert info["name"] == "OpenBankSync"
    assert info["version"]
    assert call.list_institutions()[0]["account_count"] == 2
    assert call.get_sync_runs() == []

    run = call.sync_now(provider="file", file_path=str(SEED))
    assert run["status"] == "ok"
    assert run["synced"]["accounts"] == 2
    assert call.get_sync_runs()[0]["provider"] == "file"

    store = Store(seeded_env)
    feed = store.create_feed("mcp-feed", ["demo_chequing"], "jsonl", {"path": str(tmp_path / "f.jsonl")})
    store.create_rule("coffee", {"description_contains": "coffee"}, {"set_category": "Cafe"})
    assert call.list_feeds()[0]["id"] == feed["id"]
    result = call.run_feed(feed["id"])
    assert result["rows"] == 2
    with pytest.raises(ValueError, match="unknown feed"):
        call.run_feed("feed_nope")

    assert call.enrich_now()["rules_matched"] >= 1
    rows = call.get_transactions(category="Cafe")
    assert [r["id"] for r in rows] == ["demo_tx_1"]
    assert rows[0]["category"] == "Cafe"
    assert call.get_transactions(search="payroll")[0]["id"] == "demo_tx_2"
    assert call.get_transactions(include_excluded=False)
    with pytest.raises(ValueError, match="invalid date"):
        call.get_transactions(start_date="not-a-date")
    assert (
        call.get_transactions(account_id="demo_chequing", start_date="2026-12-22", end_date="2026-12-22")[0]["id"]
        == "demo_tx_2"
    )

    all_result = call.sync_now(provider="all")
    assert all_result["provider"] == "all"
    assert all_result["results"] == {}
    key = call.create_api_key("tool-key", ["read"])
    assert key["key"].startswith("obs_key_")


def test_request_store_context(seeded_env, tmp_path):
    store = Store(seeded_env)
    token = mcp_server.set_request_store(store)
    try:
        assert mcp_server._store() is store
    finally:
        mcp_server.reset_request_store(token)
    assert mcp_server._store() is not store
