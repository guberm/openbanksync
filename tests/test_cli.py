"""CLI tests calling openbanksync.cli.main with a temporary database."""

from __future__ import annotations

import json

import pytest

from openbanksync import cli
from openbanksync.store import Store  # noqa: F401

from .conftest import SEED


@pytest.fixture()
def env_db(tmp_path, monkeypatch):
    db = tmp_path / "cli.db"
    monkeypatch.setenv("OPENBANKSYNC_DB", str(db))
    monkeypatch.setenv("OPENBANKSYNC_PUBLIC_URL", "http://127.0.0.1:8787")
    return db


def run_json(capsys, args):
    cli.main(args)
    return json.loads(capsys.readouterr().out)


def test_init_import_and_token_lifecycle(env_db, capsys):
    cli.main(["init-db"])
    assert "database ready" in capsys.readouterr().out

    imported = run_json(capsys, ["import", str(SEED)])
    assert imported["synced"] == {"connections": 1, "accounts": 2, "transactions": 4}

    created = run_json(capsys, ["token", "create", "--label", "Sure", "--account", "demo_chequing"])
    assert created["access_id"].startswith("obs_")
    assert created["setup_token"]
    assert created["claim_url"].endswith(created["claim_url"].split("/")[-1])

    listed = run_json(capsys, ["token", "list"])
    assert listed[0]["label"] == "Sure"

    rotated = run_json(capsys, ["token", "rotate", created["access_id"]])
    assert rotated["access_id"] == created["access_id"]
    assert rotated["setup_token"] != created["setup_token"]

    revoked = run_json(capsys, ["token", "revoke", created["access_id"]])
    assert revoked["revoked"] is True

    with pytest.raises(SystemExit) as exc:
        cli.main(["token", "rotate", created["access_id"]])
    assert exc.value.code == 1


def test_sync_commands(env_db, capsys):
    result = run_json(capsys, ["sync", "--provider", "file", "--file", str(SEED)])
    assert result["provider"] == "file"
    assert result["status"] == "ok"
    assert result["synced"]["accounts"] == 2

    all_result = run_json(capsys, ["sync", "--provider", "all"])
    assert all_result == {"provider": "all", "results": {}}

    with pytest.raises(SystemExit) as exc:
        cli.main(["sync", "--provider", "file", "--file", str(env_db.parent / "missing.json")])
    assert exc.value.code == 1


def test_apikey_commands(env_db, capsys):
    created = run_json(capsys, ["apikey", "create", "--label", "agent", "--scope", "read"])
    assert created["key"].startswith("obs_key_")
    assert created["scopes"] == ["read"]
    listed = run_json(capsys, ["apikey", "list"])
    assert listed[0]["id"] == created["id"]
    revoked = run_json(capsys, ["apikey", "revoke", created["id"]])
    assert revoked["revoked"] is True
    with pytest.raises(SystemExit):
        cli.main(["apikey", "create", "--scope", "bogus"])


def test_source_commands(env_db, capsys):
    added = run_json(capsys, ["source", "add", "https://u:p@bridge.test/simplefin", "--label", "Bridge"])
    assert added["id"] == 1
    assert added["host"] == "***@bridge.test/simplefin"
    listed = run_json(capsys, ["source", "list"])
    assert listed[0]["label"] == "Bridge"
    assert "p@" not in listed[0]["host"]
    updated = run_json(capsys, ["source", "update", "1", "https://u2:p2@bridge.test/simplefin", "--label", "New"])
    assert updated["updated"] is True
    removed = run_json(capsys, ["source", "remove", "1"])
    assert removed["removed"] is True


def test_feed_rule_webhook_enrich_tick_commands(env_db, tmp_path, capsys):
    cli.main(["import", str(SEED)])
    capsys.readouterr()

    path = tmp_path / "cli-feed.jsonl"
    feed = run_json(
        capsys,
        [
            "feed",
            "add",
            "--name",
            "export",
            "--destination",
            "jsonl",
            "--path",
            str(path),
            "--schedule",
            "5",
            "--field-map",
            '{"id": "id"}',
        ],
    )
    assert feed["id"].startswith("feed_")
    assert run_json(capsys, ["feed", "list"])[0]["name"] == "export"
    cli.main(["feed", "run", feed["id"]])
    out = capsys.readouterr().out
    assert '"status": "ok"' in out
    assert path.exists()
    cli.main(["feed", "run", feed["id"], "--full"])
    capsys.readouterr()
    assert len(path.read_text().splitlines()) == 6

    with pytest.raises(SystemExit):
        cli.main(["feed", "add", "--name", "bad", "--destination", "jsonl", "--field-map", "not-json"])
    with pytest.raises(SystemExit):
        cli.main(["feed", "add", "--name", "bad", "--destination", "jsonl", "--field-map", "[]"])
    with pytest.raises(SystemExit):
        cli.main(["feed", "run", "feed_missing"])
    assert run_json(capsys, ["feed", "delete", feed["id"]])["deleted"] is True

    rule = run_json(
        capsys,
        [
            "rule",
            "add",
            "--name",
            "Coffee",
            "--match",
            '{"description_contains": "COFFEE"}',
            "--actions",
            '{"set_category": "Cafe"}',
            "--priority",
            "5",
        ],
    )
    assert rule["priority"] == 5
    assert run_json(capsys, ["rule", "list"])[0]["name"] == "Coffee"
    enriched = run_json(capsys, ["enrich"])
    assert enriched["rules_matched"] == 1
    assert run_json(capsys, ["rule", "delete", str(rule["id"])])["deleted"] is True
    with pytest.raises(SystemExit):
        cli.main(["rule", "add", "--name", "bad", "--match", "[", "--actions", "{}"])
    with pytest.raises(SystemExit):
        cli.main(["rule", "add", "--name", "bad", "--match", "[]", "--actions", "{}"])

    hook = run_json(
        capsys,
        ["webhook", "add", "--name", "Hook", "--url", "https://hook.test/x", "--secret", "s3", "--event", "sync.completed"],
    )
    assert hook["events"] == ["sync.completed"]
    listed = run_json(capsys, ["webhook", "list"])
    assert listed[0]["secret"] == "***"
    assert run_json(capsys, ["webhook", "delete", hook["id"]])["deleted"] is True

    tick = run_json(capsys, ["tick"])
    assert tick == {"synced": {}, "feeds": []}


def test_scheduler_command_interrupts(env_db, capsys, monkeypatch):
    monkeypatch.setattr(cli.time, "sleep", lambda _seconds: (_ for _ in ()).throw(KeyboardInterrupt()))
    cli.main(["scheduler", "--interval", "1"])
    out = capsys.readouterr().out
    assert "scheduler running" in out
    assert "scheduler stopped" in out


def test_plaid_cli_with_fake_provider(env_db, capsys, monkeypatch):
    class FakeClient:
        env = "sandbox"

        def create_link_token(self, user_id=None, client_name="OpenBankSync"):
            return "link-new"

        def institutions_search(self, query):
            assert query == "test"
            return [{"institution_id": "ins_1", "name": "Test Bank", "country_codes": ["CA"], "url": "https://t.bank"}]

    class FakePlaid:
        def __init__(self):
            self.client = FakeClient()

        def update_link_token(self, store, item_id):
            assert item_id == "item_1"
            return "link-update"

        def exchange_and_store(self, store, public_token, institution_id=None, institution_name=None):
            store.add_plaid_item(public_token, "access-" + public_token, "plaid_" + public_token, institution_id, institution_name)
            return {"item_id": public_token, "connection_id": "plaid_" + public_token}

        def remove_item(self, store, item_id):
            return store.remove_plaid_item(item_id)

    monkeypatch.setattr(cli, "PlaidProvider", FakePlaid)
    link = run_json(capsys, ["plaid", "link-token"])
    assert link == {"link_token": "link-new", "env": "sandbox"}
    update = run_json(capsys, ["plaid", "update-link", "item_1"])
    assert update == {"item_id": "item_1", "link_token": "link-update"}
    created = run_json(
        capsys, ["plaid", "exchange", "item_1", "--institution-id", "ins_1", "--institution-name", "Test Bank"]
    )
    assert created == {"item_id": "item_1", "connection_id": "plaid_item_1"}
    items = run_json(capsys, ["plaid", "items"])
    assert items[0]["item_id"] == "item_1"
    assert "access_token" not in items[0]
    assert run_json(capsys, ["plaid", "search", "test"])[0]["name"] == "Test Bank"
    assert run_json(capsys, ["plaid", "remove", "item_1"])["removed"] is True


def test_mx_cli_widget_url(env_db, capsys, monkeypatch):
    class FakeClient:
        env = "development"

    class FakeMx:
        def __init__(self):
            self.client = FakeClient()

        def widget_url(self, store):
            store.set_setting("mx_user_guid", "USR-1")
            return "https://widget.mx.test/connect"

    monkeypatch.setattr(cli, "MxProvider", FakeMx)
    result = run_json(capsys, ["mx", "widget-url"])
    assert result == {"url": "https://widget.mx.test/connect", "env": "development"}
