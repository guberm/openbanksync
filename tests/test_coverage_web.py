"""Coverage gap tests for the server-rendered admin UI."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from openbanksync import web
from openbanksync.app import create_app
from openbanksync.config import Settings

from .conftest import SEED


def make_app(tmp_path, **kwargs):
    settings = Settings(database_path=tmp_path / "web-coverage.db", public_base_url="http://testserver", **kwargs)
    app = create_app(settings)
    app.state.store.upsert_snapshot(json.loads(SEED.read_text()))
    return app


LOCKED_POSTS = [
    "/ui/grants/x/rotate",
    "/ui/grants/x/revoke",
    "/ui/sync/plaid",
    "/ui/plaid/remove/x",
    "/ui/sources/add",
    "/ui/sources/1/update",
    "/ui/sources/1/delete",
    "/ui/feeds/create",
    "/ui/feeds/x/run",
    "/ui/feeds/x/delete",
    "/ui/rules/create",
    "/ui/rules/1/delete",
    "/ui/enrich",
    "/ui/webhooks/create",
    "/ui/webhooks/x/delete",
    "/ui/keys/create",
    "/ui/keys/x/revoke",
    "/ui/import",
]

LOCKED_GETS = [
    "/ui/accounts",
    "/ui/add",
    "/ui/grants",
    "/ui/connections",
    "/ui/plaid",
    "/ui/mx",
    "/ui/mx/connect",
    "/ui/sources",
    "/ui/transactions",
    "/ui/feeds",
    "/ui/rules",
    "/ui/webhooks",
    "/ui/keys",
    "/ui/sync",
]


@pytest.mark.parametrize("path", LOCKED_GETS + LOCKED_POSTS)
def test_locked_ui_guards_redirect_every_route(tmp_path, path):
    app = make_app(tmp_path, admin_password="pw", secret_key="signing")
    client = TestClient(app)
    if path in LOCKED_GETS:
        response = client.get(path, follow_redirects=False)
    else:
        response = client.post(path, data={}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/ui/login")


def test_ui_helpers_and_notice(tmp_path):
    assert web._ts("not-a-number") == "not-a-number"
    assert web._ts(None) == "-"
    assert web._ts(1798012800).endswith("UTC")
    app = make_app(tmp_path)
    client = TestClient(app)
    text = client.get("/ui?notice=Savalready").text
    assert '<p class="notice" role="status">Savalready</p>' in text


def test_add_accounts_page_plaid_configured(tmp_path):
    app = make_app(tmp_path, plaid_client_id="cid", plaid_secret="sec")
    text = TestClient(app).get("/ui/add").text
    assert "Configured" in text
    assert "Open Plaid" in text


def test_connections_page_reconnect_hints_and_sync_buttons(tmp_path):
    app = make_app(tmp_path)
    store = app.state.store
    store.mark_connection_status("demo_bank", "requires_reauth")
    store.add_plaid_item("item_conn", "access", "plaid_item_conn", "ins_1", "Plaid Bank")
    store.mark_connection_status("plaid_item_conn", "requires_reauth")
    store.upsert_snapshot(
        {"connections": [{"conn_id": "sfin_conn", "name": "SF Bank", "status": "requires_reauth"}], "accounts": []},
        provider="simplefin",
    )
    store.add_simplefin_source("bridge", "https://u:pass@bridge.test/simplefin")

    client = TestClient(app)
    text = client.get("/ui/connections").text
    assert "Reconnect with Plaid" in text
    assert "Update SimpleFIN source" in text
    assert "Re-import or reconnect this source" in text
    assert "Sync Plaid now" in text
    assert "Sync SimpleFIN now" in text


def test_feed_create_branches_and_run_error_redirect(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    store = app.state.store
    client = TestClient(app)

    hook = client.post(
        "/ui/feeds/create",
        data={"name": "hook-no-secret", "destination": "webhook", "url": "https://hook.test/x", "secret": ""},
        follow_redirects=False,
    )
    assert hook.status_code == 303
    assert "notice=" in hook.headers["location"]
    assert store.list_feeds()[-1]["config"] == {"url": "https://hook.test/x"}

    # Exercise the branch where the validated destination is neither a file nor webhook.
    monkeypatch.setattr(web, "DESTINATIONS", ("webhook", "other"))
    other = client.post(
        "/ui/feeds/create",
        data={"name": "other-dest", "destination": "other"},
        follow_redirects=False,
    )
    assert other.status_code == 303
    assert "notice=" in other.headers["location"]
    assert store.list_feeds()[-1]["destination"] == "other"

    bad = store.create_feed("bad-jsonl", None, "jsonl", {})
    failed = client.post(f"/ui/feeds/{bad['id']}/run", follow_redirects=False)
    assert failed.status_code == 303
    assert "error=" in failed.headers["location"]


def test_keys_page_shows_revoked_key_without_action(tmp_path):
    app = make_app(tmp_path)
    store = app.state.store
    created = store.create_api_key("revoked-key", ["read"])
    assert store.revoke_api_key(created["id"]) is True
    text = TestClient(app).get("/ui/keys").text
    assert created["id"] in text
    assert "revoked" in text
    assert f'action="/ui/keys/{created["id"]}/revoke"' not in text
