"""Admin UI tests."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from openbanksync import web
from openbanksync.app import create_app
from openbanksync.config import Settings
from openbanksync.providers import MxError, PlaidError, ProviderError

from .conftest import SEED

PAGES = [
    "/ui",
    "/ui/accounts",
    "/ui/add",
    "/ui/grants",
    "/ui/connections",
    "/ui/transactions",
    "/ui/feeds",
    "/ui/rules",
    "/ui/webhooks",
    "/ui/keys",
    "/ui/sync",
    "/ui/plaid",
    "/ui/mx",
    "/ui/sources",
]


def make_app(tmp_path, **kwargs):
    settings = Settings(database_path=tmp_path / "ui.db", public_base_url="http://testserver", **kwargs)
    app = create_app(settings)
    app.state.store.upsert_snapshot(json.loads(SEED.read_text()))
    return app


def token_from(html: str) -> str:
    match = re.search(r"Setup token</label><pre>([^<]+)</pre>", html)
    assert match, "setup token block not found"
    return match.group(1)


def test_mx_ui_not_configured_and_connect_error(tmp_path):
    app = make_app(tmp_path)
    client = TestClient(app)
    page = client.get("/ui/mx")
    assert page.status_code == 200
    assert "Setup needed" in page.text
    assert "No MX connections yet" in page.text
    assert "MX_CLIENT_ID" in page.text
    connect = client.get("/ui/mx/connect", follow_redirects=False)
    assert connect.status_code == 303
    assert connect.headers["location"].startswith("/ui/mx?error=")
    assert "not%20configured" in connect.headers["location"]


def test_mx_ui_configured_flow_and_connections(tmp_path, monkeypatch):
    app = make_app(
        tmp_path,
        mx_client_id="cid",
        mx_api_key="key",
        mx_env="production",
    )
    store = app.state.store
    store.set_setting("mx_user_guid", "USR-1")
    store.upsert_snapshot(
        {"connections": [{"conn_id": "mx_MBR-1", "name": "MBNA", "status": "requires_reauth"}], "accounts": []},
        provider="mx",
    )
    client = TestClient(app)
    page = client.get("/ui/mx")
    assert "Configured" in page.text
    assert "production" in page.text
    assert "Connect a bank with MX" in page.text
    assert "MBNA" in page.text
    assert "Sync MX now" in page.text

    monkeypatch.setattr(web.MxProvider, "widget_url", lambda self, store: "https://widget.mx.test/connect")
    connect = client.get("/ui/mx/connect", follow_redirects=False)
    assert connect.status_code == 303
    assert connect.headers["location"] == "https://widget.mx.test/connect"

    def fail_widget(self, store):
        raise MxError("mx down")

    monkeypatch.setattr(web.MxProvider, "widget_url", fail_widget)
    failed = client.get("/ui/mx/connect", follow_redirects=False)
    assert failed.status_code == 303
    assert "mx%20down" in failed.headers["location"]

    conn = client.get("/ui/connections").text
    assert "Reconnect with MX" in conn
    assert "Sync MX now" in conn
    assert "MX: <a href=\"/ui/mx\">MX connection</a> (configured)" in conn

    monkeypatch.setattr(web, "sync_and_record", lambda store, provider: {"status": "ok", "synced": {"accounts": 0}})
    synced = client.post("/ui/sync/mx", follow_redirects=False)
    assert synced.status_code == 303
    assert "notice=" in synced.headers["location"]


def test_mx_card_configured_on_add_page(tmp_path):
    app = make_app(tmp_path, mx_client_id="cid", mx_api_key="key")
    text = TestClient(app).get("/ui/add").text
    assert "Open MX" in text
    assert "Configured" in text


def test_pages_open_when_unlocked(tmp_path):
    app = make_app(tmp_path)
    client = TestClient(app)
    for path in PAGES:
        assert client.get(path).status_code == 200, path
    root = client.get("/", follow_redirects=False)
    assert root.status_code == 307
    assert root.headers["location"] == "/ui"
    assert client.get("/ui/login", follow_redirects=False).status_code == 303
    assert client.get("/healthz").json()["status"] == "ok"


def test_add_accounts_and_import_snapshot(tmp_path):
    app = make_app(tmp_path)
    client = TestClient(app)
    add_page = client.get("/ui/add").text
    assert "Open Plaid" in add_page
    assert "Open MX" in add_page
    assert "Manage SimpleFIN sources" in add_page
    assert "Import a JSON snapshot" in add_page

    bad_json = client.post("/ui/import", data={"snapshot": "{"}, follow_redirects=False)
    assert bad_json.status_code == 303
    assert "Invalid%20snapshot" in bad_json.headers["location"]
    bad_shape = client.post("/ui/import", data={"snapshot": "[]"}, follow_redirects=False)
    assert "Invalid%20snapshot" in bad_shape.headers["location"]

    ok = client.post("/ui/import", data={"snapshot": SEED.read_text()}, follow_redirects=False)
    assert ok.status_code == 303
    assert ok.headers["location"].startswith("/ui/accounts?notice=")
    assert "Imported%20snapshot" in ok.headers["location"]

    empty_app = create_app(Settings(database_path=tmp_path / "empty-ui.db", public_base_url="http://testserver"))
    empty = TestClient(empty_app).get("/ui").text
    assert "No accounts yet" in empty
    assert "No connections yet" in empty
    assert "No sync runs yet" in empty


def test_locked_ui_login_logout(tmp_path):
    app = make_app(tmp_path, admin_password="pw", secret_key="signing")
    client = TestClient(app)
    resp = client.get("/ui", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"].startswith("/ui/login")
    assert client.get("/ui/login").status_code == 200
    assert client.post("/ui/grants/create", data={"label": "x"}, follow_redirects=False).status_code == 303

    wrong = client.post("/ui/login", data={"password": "nope"}, follow_redirects=False)
    assert wrong.status_code == 303
    assert "error=Wrong" in wrong.headers["location"]

    ok = client.post("/ui/login", data={"password": "pw", "next": "/ui/grants"}, follow_redirects=False)
    assert ok.status_code == 303
    assert ok.headers["location"] == "/ui/grants"
    assert client.get("/ui").status_code == 200
    assert "/ui/logout" in client.get("/ui").text

    out = client.post("/ui/logout", follow_redirects=False)
    assert out.status_code == 303
    assert client.get("/ui", follow_redirects=False).status_code == 303


def test_login_rejects_external_next(tmp_path):
    app = make_app(tmp_path, admin_password="pw", secret_key="signing")
    client = TestClient(app)
    ok = client.post("/ui/login", data={"password": "pw", "next": "https://evil.test"}, follow_redirects=False)
    assert ok.headers["location"] == "/ui"


def test_grants_create_rotate_revoke(tmp_path):
    app = make_app(tmp_path)
    client = TestClient(app)
    resp = client.post("/ui/grants/create", data={"label": "Sure", "account": "demo_chequing"})
    assert resp.status_code == 200
    setup_token = token_from(resp.text)
    assert len(setup_token) > 20
    access = app.state.store.list_accesses()[0]
    assert access["label"] == "Sure"
    assert json.loads(access["scope_account_ids"]) == ["demo_chequing"]
    assert access["id"] in client.get("/ui/grants").text
    assert "Chequing" in client.get("/ui/grants").text

    rotated = client.post(f"/ui/grants/{access['id']}/rotate")
    assert rotated.status_code == 200
    new_token = token_from(rotated.text)
    assert new_token != setup_token

    revoked = client.post(f"/ui/grants/{access['id']}/revoke", follow_redirects=False)
    assert revoked.status_code == 303
    assert "revoked" in revoked.headers["location"]
    assert "revoked" in client.get("/ui/grants").text
    again = client.post(f"/ui/grants/{access['id']}/rotate", follow_redirects=False)
    assert again.status_code == 303
    assert "error=" in again.headers["location"]


def test_transactions_filters(tmp_path):
    app = make_app(tmp_path)
    client = TestClient(app)
    text = client.get("/ui/transactions?account=demo_chequing&q=COFFEE").text
    assert "COFFEE SHOP" in text
    assert "PAYROLL" not in text
    pending = client.get("/ui/transactions?pending=1").text
    assert "GROCERY STORE" in pending
    no_pending = client.get("/ui/transactions").text
    assert "GROCERY STORE" not in no_pending
    empty_app = create_app(Settings(database_path=tmp_path / "empty.db", public_base_url="http://testserver"))
    empty = TestClient(empty_app).get("/ui/transactions").text
    assert "No transactions" in empty


def test_connections_page_and_sync(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    client = TestClient(app)
    text = client.get("/ui/connections").text
    assert "Demo Credit Union" in text
    assert "Plaid connection" in text

    bad = client.post("/ui/sync/csv", follow_redirects=False)
    assert "error=" in bad.headers["location"]

    monkeypatch.setattr(
        web, "sync_and_record", lambda store, provider: {"status": "ok", "synced": {"accounts": 1}}
    )
    ok = client.post("/ui/sync/plaid", follow_redirects=False)
    assert "notice=" in ok.headers["location"]

    def boom(store, provider):
        raise ProviderError("plaid down")

    monkeypatch.setattr(web, "sync_and_record", boom)
    fail = client.post("/ui/sync/plaid", follow_redirects=False)
    assert "plaid%20down" in fail.headers["location"]


def test_sources_crud(tmp_path):
    app = make_app(tmp_path)
    store = app.state.store
    client = TestClient(app)
    missing = client.post("/ui/sources/add", data={}, follow_redirects=False)
    assert "error=" in missing.headers["location"]
    added = client.post(
        "/ui/sources/add", data={"label": "Bridge", "access_url": "https://id:secret@bridge.test/simplefin"}, follow_redirects=False
    )
    assert "notice=" in added.headers["location"]
    source = store.list_simplefin_sources()[0]
    assert source["label"] == "Bridge"
    page = client.get(f"/ui/sources?edit={source['id']}").text
    assert "Update source" in page
    assert "bridge.test" in page
    add_page = client.get("/ui/add").text
    assert "1 source" in add_page
    updated = client.post(
        f"/ui/sources/{source['id']}/update", data={"access_url": "https://id2:s2@other.test/simplefin", "label": "New"}, follow_redirects=False
    )
    assert "notice=" in updated.headers["location"]
    assert store.list_simplefin_sources()[0]["label"] == "New"
    missing_upd = client.post("/ui/sources/999/update", data={"access_url": "https://x:y@h/simplefin"}, follow_redirects=False)
    assert "not%20found" in missing_upd.headers["location"]
    deleted = client.post(f"/ui/sources/{source['id']}/delete", follow_redirects=False)
    assert "notice=" in deleted.headers["location"]
    assert store.list_simplefin_sources() == []
    missing_del = client.post("/ui/sources/999/delete", follow_redirects=False)
    assert "not%20found" in missing_del.headers["location"]
    assert "No sources yet" in client.get("/ui/sources").text


def test_feeds_ui(tmp_path):
    app = make_app(tmp_path)
    store = app.state.store
    client = TestClient(app)
    bad = client.post("/ui/feeds/create", data={"name": "", "destination": "csv"}, follow_redirects=False)
    assert "error=" in bad.headers["location"]
    bad_dest = client.post("/ui/feeds/create", data={"name": "x", "destination": "ftp"}, follow_redirects=False)
    assert "error=" in bad_dest.headers["location"]
    bad_map = client.post(
        "/ui/feeds/create", data={"name": "x", "destination": "csv", "path": "/tmp/x.csv", "field_map": "[1,2]"}, follow_redirects=False
    )
    assert "Invalid%20field%20map" in bad_map.headers["location"]
    path = tmp_path / "ui-feed.csv"
    created = client.post(
        "/ui/feeds/create",
        data={
            "name": "UI feed",
            "destination": "csv",
            "path": str(path),
            "schedule_minutes": "15",
            "field_map": '{"date": "date", "amount": "amount"}',
            "account": "demo_chequing",
        },
        follow_redirects=False,
    )
    assert "notice=" in created.headers["location"]
    feed = store.list_feeds()[0]
    assert feed["schedule_minutes"] == 15
    assert feed["field_map"] == {"date": "date", "amount": "amount"}
    page = client.get("/ui/feeds").text
    assert "UI feed" in page
    ran = client.post(f"/ui/feeds/{feed['id']}/run", follow_redirects=False)
    assert "Feed%20ran" in ran.headers["location"]
    assert path.exists()
    missing = client.post("/ui/feeds/feed_nope/run", follow_redirects=False)
    assert "not%20found" in missing.headers["location"]
    deleted = client.post(f"/ui/feeds/{feed['id']}/delete", follow_redirects=False)
    assert "notice=" in deleted.headers["location"]
    missing_del = client.post("/ui/feeds/feed_nope/delete", follow_redirects=False)
    assert "not%20found" in missing_del.headers["location"]


def test_webhook_feed_ui_secret(tmp_path):
    app = make_app(tmp_path)
    client = TestClient(app)
    resp = client.post(
        "/ui/feeds/create",
        data={"name": "hook", "destination": "webhook", "url": "https://hook.test/x", "secret": "s3"},
        follow_redirects=False,
    )
    assert "notice=" in resp.headers["location"]
    feed = app.state.store.list_feeds()[0]
    assert feed["config"] == {"url": "https://hook.test/x", "secret": "s3"}
    bad_sched = client.post(
        "/ui/feeds/create",
        data={"name": "hook2", "destination": "jsonl", "path": str(tmp_path / "x.jsonl"), "schedule_minutes": "abc"},
        follow_redirects=False,
    )
    assert "notice=" in bad_sched.headers["location"]
    assert app.state.store.list_feeds()[1]["schedule_minutes"] is None


def test_rules_ui(tmp_path):
    app = make_app(tmp_path)
    store = app.state.store
    client = TestClient(app)
    no_name = client.post("/ui/rules/create", data={"name": "", "match": "{}", "actions": "{}"}, follow_redirects=False)
    assert "error=" in no_name.headers["location"]
    bad_json = client.post("/ui/rules/create", data={"name": "r", "match": "{", "actions": "{}"}, follow_redirects=False)
    assert "Invalid%20rule%20JSON" in bad_json.headers["location"]
    not_obj = client.post("/ui/rules/create", data={"name": "r", "match": "[]", "actions": "{}"}, follow_redirects=False)
    assert "Invalid%20rule%20JSON" in not_obj.headers["location"]
    ok = client.post(
        "/ui/rules/create",
        data={"name": "Coffee", "priority": "abc", "match": '{"description_contains": "COFFEE"}', "actions": '{"set_category": "Cafe"}'},
        follow_redirects=False,
    )
    assert "notice=" in ok.headers["location"]
    rule = store.list_rules()[0]
    assert rule["priority"] == 100
    assert "Coffee" in client.get("/ui/rules").text
    applied = client.post("/ui/enrich", follow_redirects=False)
    assert "Enrichments%20applied" in applied.headers["location"]
    assert store.get_transaction("demo_tx_1")["category"] == "Cafe"
    deleted = client.post(f"/ui/rules/{rule['id']}/delete", follow_redirects=False)
    assert "notice=" in deleted.headers["location"]
    missing = client.post("/ui/rules/999/delete", follow_redirects=False)
    assert "not%20found" in missing.headers["location"]


def test_webhooks_ui(tmp_path):
    app = make_app(tmp_path)
    store = app.state.store
    client = TestClient(app)
    bad = client.post("/ui/webhooks/create", data={"name": "x", "url": ""}, follow_redirects=False)
    assert "error=" in bad.headers["location"]
    ok = client.post(
        "/ui/webhooks/create",
        data={"name": "Hook", "url": "https://hook.test/a", "secret": "sec", "events": "sync.completed, feed.completed"},
        follow_redirects=False,
    )
    assert "notice=" in ok.headers["location"]
    hook = store.list_webhooks()[0]
    assert hook["events"] == ["sync.completed", "feed.completed"]
    assert "Hook" in client.get("/ui/webhooks").text
    deleted = client.post(f"/ui/webhooks/{hook['id']}/delete", follow_redirects=False)
    assert "notice=" in deleted.headers["location"]
    missing = client.post("/ui/webhooks/wh_nope/delete", follow_redirects=False)
    assert "not%20found" in missing.headers["location"]


def test_api_keys_ui(tmp_path):
    app = make_app(tmp_path)
    client = TestClient(app)
    created = client.post("/ui/keys/create", data={"label": "agent", "scope": ["read", "tokens"]})
    assert created.status_code == 200
    match = re.search(r"API key</label><pre>(obs_key_[^<]+)</pre>", created.text)
    assert match, "API key not shown"
    key = match.group(1)
    assert app.state.store.verify_api_key(key)["scopes"] == ["read", "tokens"]
    page = client.get("/ui/keys").text
    assert "agent" in page
    key_id = app.state.store.list_api_keys()[0]["id"]
    revoked = client.post(f"/ui/keys/{key_id}/revoke", follow_redirects=False)
    assert "notice=" in revoked.headers["location"]
    assert app.state.store.verify_api_key(key) is None
    missing = client.post("/ui/keys/key_nope/revoke", follow_redirects=False)
    assert "not%20found" in missing.headers["location"]
    fallback = client.post("/ui/keys/create", data={"label": "ro"}, follow_redirects=False)
    assert fallback.status_code == 200
    assert app.state.store.list_api_keys()[-1]["scopes"] == ["read"]


class FakePlaid:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.configured = True
        self.client = SimpleNamespace(create_link_token=self._link)

    def _link(self, **kwargs):
        return "link-new"

    def update_link_token(self, store, item_id):
        if item_id != "item_1":
            raise KeyError(item_id)
        return "link-upd"

    def exchange_and_store(self, store, public_token, institution_name=None):
        if public_token == "fail":
            raise ProviderError("bad public token")
        return {"item_id": "item_1", "connection_id": "plaid_item_1"}

    def remove_item(self, store, item_id):
        return item_id == "item_1"


def test_plaid_ui_not_configured(tmp_path):
    app = make_app(tmp_path)
    client = TestClient(app)
    assert "not configured" in client.get("/ui/plaid").text
    resp = client.get("/ui/plaid/link-token")
    assert resp.status_code == 400


def test_plaid_ui_configured_flow(tmp_path, monkeypatch):
    app = make_app(tmp_path, plaid_client_id="cid", plaid_secret="sec", plaid_env="sandbox")
    store = app.state.store
    monkeypatch.setattr(web, "PlaidProvider", FakePlaid)
    store.add_plaid_item("item_1", "access-1", "plaid_item_1", "ins_1", "Test Bank")
    client = TestClient(app)
    page = client.get("/ui/plaid").text
    assert "Connect a bank with Plaid" in page
    assert "Test Bank" in page
    assert "Reconnect" in page
    assert "plaid-link" in client.get("/ui/plaid?reconnect=item_1").text

    token = client.get("/ui/plaid/link-token").json()
    assert token == {"link_token": "link-new"}
    update = client.get("/ui/plaid/link-token?item_id=item_1").json()
    assert update == {"link_token": "link-upd"}
    missing = client.get("/ui/plaid/link-token?item_id=nope")
    assert missing.status_code == 400

    no_token = client.post("/ui/plaid/exchange", data={}, follow_redirects=False)
    assert "public_token%20is%20required" in no_token.headers["location"]
    failed = client.post("/ui/plaid/exchange", data={"public_token": "fail"}, follow_redirects=False)
    assert "bad%20public%20token" in failed.headers["location"]
    ok = client.post(
        "/ui/plaid/exchange", data={"public_token": "public-sandbox", "institution_name": "Test Bank"}, follow_redirects=False
    )
    assert "notice=" in ok.headers["location"]
    removed = client.post("/ui/plaid/remove/item_1", follow_redirects=False)
    assert "notice=" in removed.headers["location"]
    missing_remove = client.post("/ui/plaid/remove/nope", follow_redirects=False)
    assert "not%20found" in missing_remove.headers["location"]


def test_locked_link_token_unauthorized(tmp_path, monkeypatch):
    app = make_app(tmp_path, admin_password="pw", secret_key="k", plaid_client_id="cid", plaid_secret="sec")
    monkeypatch.setattr(web, "PlaidProvider", FakePlaid)
    client = TestClient(app)
    assert client.get("/ui/plaid/link-token").status_code == 401


def test_plaid_page_missing_creds_after_link(tmp_path, monkeypatch):
    app = make_app(tmp_path, plaid_client_id="cid", plaid_secret="sec")

    class NoCredsPlaid(FakePlaid):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.configured = False

    monkeypatch.setattr(web, "PlaidProvider", NoCredsPlaid)
    client = TestClient(app)
    resp = client.get("/ui/plaid/link-token")
    assert resp.status_code == 400
    assert "not configured" in resp.json()["detail"]


def test_plaid_link_token_error_translated(tmp_path, monkeypatch):
    app = make_app(tmp_path, plaid_client_id="cid", plaid_secret="sec")

    class BoomPlaid(FakePlaid):
        def update_link_token(self, store, item_id):
            raise PlaidError("plaid says no")

    monkeypatch.setattr(web, "PlaidProvider", BoomPlaid)
    client = TestClient(app)
    resp = client.get("/ui/plaid/link-token?item_id=item_1")
    assert resp.status_code == 400
    assert "plaid says no" in resp.json()["detail"]


@pytest.mark.parametrize("path", ["/ui/grants/create", "/ui/plaid/exchange"])
def test_locked_posts_redirect(tmp_path, path):
    app = make_app(tmp_path, admin_password="pw", secret_key="k")
    client = TestClient(app)
    resp = client.post(path, data={}, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"].startswith("/ui/login")
