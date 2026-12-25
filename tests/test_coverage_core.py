"""Coverage gap tests for config, CLI, MCP, SimpleFIN, scheduler, sync, enrich, feeds and store."""

from __future__ import annotations

import base64
import importlib
import json
import runpy
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from openbanksync import cli, enrich, feeds, mcp_server, scheduler, sync
from openbanksync.config import Settings
from openbanksync.store import Store

from .conftest import SEED


def _db_env(tmp_path, monkeypatch):
    db = tmp_path / "coverage.db"
    monkeypatch.setenv("OPENBANKSYNC_DB", str(db))
    monkeypatch.setenv("OPENBANKSYNC_PUBLIC_URL", "http://127.0.0.1:8787")
    monkeypatch.delenv("OPENBANKSYNC_IMPORT_FILE", raising=False)
    return db


def _seed_store(tmp_path):
    store = Store(tmp_path / "coverage.db")
    store.upsert_snapshot(json.loads(SEED.read_text()))
    return store


# ------------------------------------------------------------------ config / entry
def test_config_from_env_invalid_ints_and_defaults(monkeypatch, tmp_path):
    for name in (
        "OPENBANKSYNC_DB",
        "OPENBANKSYNC_PUBLIC_URL",
        "OPENBANKSYNC_ADMIN_PASSWORD",
        "OPENBANKSYNC_SECRET",
        "OPENBANKSYNC_SCHEDULER",
        "OPENBANKSYNC_SYNC_MINUTES",
        "OPENBANKSYNC_FEED_INTERVAL_SECONDS",
        "PLAID_CLIENT_ID",
        "PLAID_SECRET",
        "PLAID_ENV",
        "MX_CLIENT_ID",
        "MX_API_KEY",
        "MX_ENV",
        "MX_API_VERSION",
        "MX_USER_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    defaults = Settings.from_env()
    assert defaults.public_base_url == "http://127.0.0.1:8787"
    assert defaults.sync_interval_minutes == 60
    assert defaults.feed_interval_seconds == 300
    assert defaults.scheduler_enabled is False
    assert defaults.ui_locked is False
    assert defaults.mx_env == "development"
    assert defaults.mx_api_version == "v20260929"
    assert defaults.mx_user_id == "openbanksync"

    monkeypatch.setenv("OPENBANKSYNC_DB", str(tmp_path / "env.db"))
    monkeypatch.setenv("OPENBANKSYNC_PUBLIC_URL", "http://example.test/")
    monkeypatch.setenv("OPENBANKSYNC_SYNC_MINUTES", "bad")
    monkeypatch.setenv("OPENBANKSYNC_FEED_INTERVAL_SECONDS", "also-bad")
    monkeypatch.setenv("OPENBANKSYNC_SCHEDULER", "true")
    monkeypatch.setenv("MX_CLIENT_ID", "cid")
    monkeypatch.setenv("MX_API_KEY", "key")
    monkeypatch.setenv("MX_ENV", "production")
    monkeypatch.setenv("MX_API_VERSION", "v1")
    monkeypatch.setenv("MX_USER_ID", "owner")
    configured = Settings.from_env()
    assert configured.database_path == tmp_path / "env.db"
    assert configured.public_base_url == "http://example.test"
    assert configured.sync_interval_minutes == 60
    assert configured.feed_interval_seconds == 300
    assert configured.scheduler_enabled is True
    assert configured.mx_client_id == "cid"
    assert configured.mx_api_key == "key"
    assert configured.mx_env == "production"
    assert configured.mx_api_version == "v1"
    assert configured.mx_user_id == "owner"


def test_main_module_entrypoint(monkeypatch):
    called: list[bool] = []
    monkeypatch.setattr(cli, "main", lambda: called.append(True))
    runpy.run_module("openbanksync.__main__", run_name="__main__")
    assert called == [True]


def test_main_module_import_does_not_run_cli():
    module = importlib.import_module("openbanksync.__main__")
    assert module.main is cli.main


def test_cli_helpers_serve_mcp_and_feed_branches(tmp_path, monkeypatch, capsys):
    db = _db_env(tmp_path, monkeypatch)
    assert cli._mask_url("https://host.test/simplefin") == "https://host.test/simplefin"

    # sync without --file falls through to OPENBANKSYNC_IMPORT_FILE.
    monkeypatch.setenv("OPENBANKSYNC_IMPORT_FILE", str(SEED))
    cli.main(["sync", "--provider", "file"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["synced"]["accounts"] == 2

    # serve imports and calls uvicorn.run with the built app.
    import uvicorn

    served: list[dict] = []

    def fake_run(app, **kwargs):
        served.append({"app": app, **kwargs})
        app.state.store.close()

    monkeypatch.setattr(uvicorn, "run", fake_run)
    cli.main(["serve", "--host", "0.0.0.0", "--port", "9999"])
    assert served[0]["host"] == "0.0.0.0"
    assert served[0]["port"] == 9999
    assert served[0]["app"].state.settings.database_path == db

    # mcp command delegates to mcp_server.run.
    from openbanksync import mcp_server as mcp_module

    ran: list[bool] = []
    monkeypatch.setattr(mcp_module, "run", lambda: ran.append(True))
    cli.main(["mcp"])
    assert ran == [True]

    # webhook feed options include both --url and --secret.
    feed = cli_json(capsys, cli.main, ["feed", "add", "--name", "hook", "--destination", "webhook", "--url", "https://h.test/x", "--secret", "sec"])
    assert feed["config"] == {"url": "https://h.test/x", "secret": "sec"}

    # Failed feed run exits with code 1.
    store = Store(db)
    bad = store.create_feed("bad", None, "jsonl", {})
    store.close()
    with pytest.raises(SystemExit) as exc:
        cli.main(["feed", "run", bad["id"]])
    assert exc.value.code == 1


def test_cli_runs_as_main_module(tmp_path, monkeypatch):
    _db_env(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, "argv", ["openbanksync", "init-db"])
    runpy.run_module("openbanksync.cli", run_name="__main__")


def cli_json(capsys, fn, args):
    fn(args)
    return json.loads(capsys.readouterr().out)


# --------------------------------------------------------------------- mcp_server
def test_mcp_parse_ts_variants_and_store_fallback(tmp_path, monkeypatch):
    assert mcp_server._parse_ts(123) == 123
    assert mcp_server._parse_ts(123.9) == 123
    assert mcp_server._parse_ts("-42") == -42
    assert mcp_server._parse_ts("") is None
    assert mcp_server._parse_ts(None) is None
    assert mcp_server._parse_ts("2026-12-24T12:00:00Z") == int(datetime(2026, 12, 24, 12, tzinfo=timezone.utc).timestamp())
    assert mcp_server._parse_ts("2026-12-24T12:00:00") == int(datetime(2026, 12, 24, 12, tzinfo=timezone.utc).timestamp())

    db = _db_env(tmp_path, monkeypatch)
    store = Store(db)
    store.upsert_snapshot(json.loads(SEED.read_text()))
    store.close()
    assert mcp_server._store().list_accounts()
    assert len(mcp_server.get_balances()) == 2
    assert mcp_server.get_balances(account_id="demo_visa")[0]["account_id"] == "demo_visa"


def test_mcp_sync_now_without_file_path_and_run_entrypoint(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(mcp_server, "sync_and_record", lambda store, provider, **kwargs: calls.append({"provider": provider, **kwargs}) or {"provider": provider})
    result = mcp_server.sync_now(provider="file")
    assert result["provider"] == "file"
    assert calls == [{"provider": "file"}]

    ran: list[bool] = []
    monkeypatch.setattr(mcp_server, "mcp", SimpleNamespace(run=lambda: ran.append(True)))
    mcp_server.run()
    assert ran == [True]


def test_mcp_server_script_entrypoint(monkeypatch):
    from mcp.server.mcpserver import MCPServer

    ran: list[bool] = []
    monkeypatch.setattr(MCPServer, "run", lambda self: ran.append(True))
    runpy.run_module("openbanksync.mcp_server", run_name="__main__")
    assert ran == [True]


# ----------------------------------------------------------------------- simplefin
def _claim_headers(client, app, scope=None):
    created = app.state.store.create_access("coverage", scope)
    claim_url = f"{app.state.settings.public_base_url}/simplefin/claim/{created['token']}"
    path = claim_url.split("://", 1)[1].split("/", 1)[1]
    access_url = client.post("/" + path).text.strip()
    creds = access_url.split("://", 1)[1].split("@", 1)[0]
    token = base64.b64encode(creds.encode()).decode()
    return created, access_url, {"Authorization": f"Basic {token}"}


def test_simplefin_bad_auth_and_invalid_query_params(app, client):
    assert client.get("/simplefin/accounts").status_code == 403
    bad_headers = [
        {"Authorization": "Bearer abc"},
        {"Authorization": "Basic !!!!"},
        {"Authorization": "Basic " + base64.b64encode(b"\xff\xfe").decode()},
        {"Authorization": "Basic " + base64.b64encode(b"nocolon").decode()},
    ]
    for headers in bad_headers:
        assert client.get("/simplefin/accounts", headers=headers).status_code == 403

    _created, _url, headers = _claim_headers(client, app)
    response = client.get("/simplefin/accounts?start-date=bad&end-date=oops", headers=headers)
    assert response.status_code == 200
    assert len(response.json()["accounts"]) == 2


def test_simplefin_invalid_scope_json_and_portless_claim(app, client):
    created, _url, headers = _claim_headers(client, app)
    app.state.store.conn.execute("UPDATE accesses SET scope_account_ids = ? WHERE id = ?", ("not-json", created["access_id"]))
    app.state.store.conn.commit()
    response = client.get("/simplefin/accounts", headers=headers)
    assert response.status_code == 200
    assert response.json()["accounts"] == []

    app.state.settings.public_base_url = "http://example.test/simplefin"
    second = app.state.store.create_access("portless", None)
    claim_url = f"http://example.test/simplefin/claim/{second['token']}"
    path = claim_url.split("://", 1)[1].split("/", 1)[1]
    access_url = client.post("/" + path).text.strip()
    assert access_url.startswith("http://obs_")
    assert "@example.test/simplefin" in access_url


# ------------------------------------------------------------------------ scheduler
def test_scheduler_tick_reports_provider_error(tmp_path, monkeypatch):
    store = _seed_store(tmp_path)
    store.add_simplefin_source("bridge", "https://u:p@bridge.test/simplefin")
    settings = Settings(database_path=tmp_path / "coverage.db", public_base_url="http://127.0.0.1:8787", sync_interval_minutes=60)
    monkeypatch.setattr(scheduler, "sync_and_record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    result = scheduler.run_tick(store, settings, ts=1000)
    assert result["synced"]["simplefin"] == {"provider": "simplefin", "status": "error", "error": "boom"}


def test_scheduler_loop_survives_tick_exception(tmp_path, monkeypatch):
    settings = Settings(database_path=tmp_path / "coverage.db", public_base_url="http://127.0.0.1:8787", sync_interval_minutes=0)
    monkeypatch.setattr(scheduler, "run_tick", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    stop = threading.Event()
    thread = threading.Thread(target=scheduler.scheduler_loop, args=(settings, stop, 0.01))
    thread.start()
    time.sleep(0.05)
    stop.set()
    thread.join(timeout=2)
    assert not thread.is_alive()


# ----------------------------------------------------------------------------- sync
def test_sync_and_record_zero_counts_skips_enrichment(tmp_path):
    store = _seed_store(tmp_path)
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"connections": [], "accounts": []}))
    result = sync.sync_and_record(store, "file", path=str(empty))
    assert result["status"] == "ok"
    assert result["synced"] == {"connections": 0, "accounts": 0, "transactions": 0}
    assert result["enrichments"] == {}


# --------------------------------------------------------------------------- enrich
def test_apply_rules_skips_excluded_and_transfer_branches(tmp_path):
    store = _seed_store(tmp_path)
    store.update_transaction("demo_tx_1", excluded=1)
    store.create_rule("all", {}, {"set_category": "Every"})
    enrich.apply_rules(store)
    assert store.get_transaction("demo_tx_1")["category"] is None
    assert store.get_transaction("demo_tx_2")["category"] == "Every"

    transfer_store = Store(tmp_path / "transfer-branches.db")
    day = 1_700_000_000
    payload = {
        "connections": [{"conn_id": "c1", "name": "Bank"}],
        "accounts": [
            {
                "id": "acct-a",
                "conn_id": "c1",
                "name": "A",
                "transactions": [
                    {"id": "a1", "amount": "-10.00", "description": "OUT", "transacted_at": day, "posted": day},
                    {"id": "a2", "amount": "10.00", "description": "BACK", "transacted_at": day + 86400, "posted": day + 86400},
                ],
            },
            {
                "id": "acct-b",
                "conn_id": "c1",
                "name": "B",
                "transactions": [
                    {"id": "b1", "amount": "-10.00", "description": "OUT", "transacted_at": day + 86400, "posted": day + 86400},
                ],
            },
        ],
    }
    transfer_store.upsert_snapshot(payload)
    assert enrich.match_transfers(transfer_store) == 1
    assert transfer_store.get_transaction("a1")["transfer_group"] is None
    assert transfer_store.get_transaction("a2")["transfer_group"] == transfer_store.get_transaction("b1")["transfer_group"]


def test_mark_duplicates_same_transaction_id_guard():
    row = {
        "id": "t1",
        "account_id": "a1",
        "amount": "-1.00",
        "payee": "Shop",
        "description": "Shop",
        "transacted_at": 1000,
        "posted": 1000,
    }

    class FakeStore:
        def list_accounts(self):
            return [{"id": "a1"}]

        def list_transactions(self, *args, **kwargs):
            return [row, dict(row)]

        def update_transaction(self, *args, **kwargs):
            raise AssertionError("same id must not be marked duplicate")

    assert enrich.mark_duplicates(FakeStore()) == 0


# ---------------------------------------------------------------------------- feeds
def test_feeds_branches_missing_paths_none_values_and_empty_runs(tmp_path):
    store = _seed_store(tmp_path)
    assert feeds._date("bad") == ""
    assert feeds._csv_value(None) == ""
    assert feeds._csv_value({"a": 1}) == '{"a": 1}'

    jsonl = store.create_feed("jsonl-bad", None, "jsonl", {})
    result = feeds.run_feed(store, jsonl)
    assert result["status"] == "error"
    assert "jsonl feed needs config.path" in result["error"]

    csv_path = tmp_path / "all.csv"
    csv_feed = store.create_feed("csv-all", None, "csv", {"path": str(csv_path)})
    first = feeds.run_feed(store, csv_feed)
    assert first["status"] == "ok"
    assert first["rows"] == 3
    assert csv_path.exists()
    second = feeds.run_feed(store, store.get_feed(csv_feed["id"]))
    assert second["status"] == "ok"
    assert second["rows"] == 0

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    hook = store.create_feed("hook-empty-second", None, "webhook", {"url": "https://hook.test/feed"})
    transport = httpx.MockTransport(handler)
    assert feeds.run_feed(store, hook, transport=transport)["rows"] == 3
    assert feeds.run_feed(store, store.get_feed(hook["id"]), transport=transport)["rows"] == 0
    assert len(seen) == 1


# ---------------------------------------------------------------------------- store
def test_store_migration_adds_columns(tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE connections (id TEXT PRIMARY KEY, name TEXT NOT NULL, institution_id TEXT, institution_name TEXT, "
        "institution_domain TEXT, institution_url TEXT, provider TEXT NOT NULL DEFAULT 'manual', "
        "status TEXT NOT NULL DEFAULT 'good', created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE transactions (id TEXT PRIMARY KEY, account_id TEXT NOT NULL, posted INTEGER NOT NULL DEFAULT 0, "
        "transacted_at INTEGER, amount TEXT NOT NULL, description TEXT NOT NULL, payee TEXT, memo TEXT, "
        "pending INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)"
    )
    conn.commit()
    conn.close()

    store = Store(db)
    connection_cols = {row[1] for row in store.conn.execute("PRAGMA table_info(connections)")}
    transaction_cols = {row[1] for row in store.conn.execute("PRAGMA table_info(transactions)")}
    assert {"provider_item_id", "last_sync_at"} <= connection_cols
    assert {"category", "tags", "transfer_group", "duplicate_of", "excluded"} <= transaction_cols
    store.close()


def test_store_misc_noop_and_missing_paths(tmp_path):
    store = Store(tmp_path / "store.db")
    created = store.create_access("revoked-before-claim", None)
    assert store.revoke_access(created["access_id"]) is True
    assert store.claim_setup_token(created["token"]) is None
    assert store.delete_transactions([]) == 0

    store.update_connection("missing", ignored="x")
    assert store.delete_connection("missing") is False

    store.update_transaction("missing")
    store.update_plaid_item("missing", ignored="x")
    assert store.remove_plaid_item("missing") is False

    assert store.get_setting("missing", "fallback") == "fallback"
    assert store.get_setting("missing") is None
    store.set_setting("flag", "on")
    assert store.get_setting("flag") == "on"
    store.set_setting("flag", None)
    assert store.get_setting("flag") is None

    feed = store.create_feed("feeds", None, "jsonl", {"path": str(tmp_path / "x.jsonl")})
    assert store.update_feed(feed["id"], ignored=True) is False
    assert store.update_feed("missing", name="nope") is False
    assert store.update_feed(feed["id"], config={}, field_map=None, account_ids=None, enabled=False) is True
    updated = store.get_feed(feed["id"])
    assert updated["config"] == {}
    assert updated["field_map"] is None
    assert updated["account_ids"] is None
    assert updated["enabled"] is False

    rule = store.create_rule("rule", {}, {}, priority=10)
    assert store.update_rule(rule["id"], ignored=True) is False
    assert store.update_rule(rule["id"], name="renamed", priority=5, match={"all": True}, actions={"set_memo": "m"}, enabled=False) is True
    disabled = store.get_rule(rule["id"])
    assert disabled["name"] == "renamed"
    assert disabled["enabled"] is False
    assert disabled["match"] == {"all": True}
    assert store.update_rule(rule["id"], enabled=True) is True
    assert store.get_rule(rule["id"])["enabled"] is True
    assert store.update_rule(99999, name="nope") is False

    store.upsert_snapshot(
        {
            "connections": [{"conn_id": "cnull", "name": "Null Bank"}],
            "accounts": [{"id": "a-null", "conn_id": "cnull", "name": "No balance"}],
        }
    )
    assert store.list_accounts()[-1]["balance"] == "0"
    store.close()


def test_store_delete_connection_variants(tmp_path):
    store = _seed_store(tmp_path)
    assert store.delete_connection("demo_bank") is True
    assert store.delete_connection("demo_bank") is False
    assert store.get_connection("demo_bank") is None
