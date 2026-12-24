"""MCP tool tests (calling the registered tool functions directly)."""

from __future__ import annotations

import base64

import pytest

from openbanksync import mcp_server
from openbanksync.config import Settings
from openbanksync.store import Store

from .conftest import SEED


def _call(tool, *args, **kwargs):
    fn = getattr(tool, "fn", tool)
    return fn(*args, **kwargs)


@pytest.fixture()
def seeded(tmp_path, monkeypatch):
    db = tmp_path / "mcp.db"
    monkeypatch.setenv("OPENBANKSYNC_DB", str(db))
    monkeypatch.setenv("OPENBANKSYNC_PUBLIC_URL", "http://127.0.0.1:8787")
    store = Store(db)
    store.upsert_snapshot(__import__("json").loads(SEED.read_text()))
    store.close()
    return db


def test_server_info(seeded):
    info = _call(mcp_server.server_info)
    assert info["name"] == "OpenBankSync"
    assert info["connections"] == 1
    assert info["accounts"] == 2


def test_list_connections_and_accounts(seeded):
    conns = _call(mcp_server.list_connections)
    assert conns[0]["name"] == "Demo Credit Union"
    accounts = _call(mcp_server.list_accounts)
    assert {a["id"] for a in accounts} == {"demo_chequing", "demo_visa"}
    only = _call(mcp_server.list_accounts, connection_id="nope")
    assert only == []


def test_get_balances(seeded):
    balances = _call(mcp_server.get_balances, account_id="demo_visa")
    assert balances == [
        {
            "account_id": "demo_visa",
            "name": "VISA Classic",
            "currency": "CAD",
            "balance": "-234.50",
            "available_balance": "4765.50",
            "balance_date": 1798012800,
        }
    ]


def test_get_transactions_filters(seeded):
    rows = _call(mcp_server.get_transactions, account_id="demo_chequing")
    assert [r["id"] for r in rows] == ["demo_tx_2", "demo_tx_1"]
    assert rows[0]["date"] == "2026-12-22"

    pending = _call(mcp_server.get_transactions, include_pending=True)
    assert "demo_tx_3" in [r["id"] for r in pending]

    window = _call(mcp_server.get_transactions, account_id="demo_chequing", start_date="2026-12-22", end_date="2026-12-22")
    assert [r["id"] for r in window] == ["demo_tx_2"]


def test_sync_now_file_provider(seeded):
    result = _call(mcp_server.sync_now, provider="file", file_path=str(SEED))
    assert result["synced"]["accounts"] == 2


def test_create_setup_token(seeded):
    out = _call(mcp_server.create_setup_token, label="test")
    assert out["access_id"].startswith("obs_")
    claim_url = base64.b64decode(out["setup_token"]).decode()
    assert claim_url == out["claim_url"]
    assert "/simplefin/claim/" in claim_url
