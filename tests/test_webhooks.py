"""Webhook delivery tests."""

from __future__ import annotations

import hashlib
import hmac
import json

import httpx

from openbanksync.store import Store
from openbanksync.webhooks import deliver_event, sign_payload


def test_sign_payload():
    body = b'{"a":1}'
    expected = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    assert sign_payload("secret", body) == expected


def test_deliver_event_signed_and_filtered(tmp_path):
    store = Store(tmp_path / "hooks.db")
    store.create_webhook("all", "https://hook.test/all", "s3", ["sync.completed"])
    store.create_webhook("disabled", "https://hook.test/off", None, [], enabled=False)
    other = store.create_webhook("other", "https://hook.test/other", None, ["feed.completed"])
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    result = deliver_event(store, "sync.completed", {"provider": "plaid"}, transport=httpx.MockTransport(handler))
    assert result == {"delivered": 1, "failed": 0}
    assert len(seen) == 1
    request = seen[0]
    assert request.headers["x-openbanksync-event"] == "sync.completed"
    expected_sig = sign_payload("s3", request.content)
    assert request.headers["x-openbanksync-signature"] == expected_sig
    payload = json.loads(request.content)
    assert payload["event"] == "sync.completed"
    assert payload["data"] == {"provider": "plaid"}
    deliveries = store.list_webhook_deliveries()
    assert deliveries[0]["webhook_id"] != other["id"]
    assert deliveries[0]["ok"] == 1
    assert deliveries[0]["status_code"] == 200


def test_deliver_failures(tmp_path):
    store = Store(tmp_path / "hooks.db")
    store.create_webhook("bad", "https://hook.test/bad", None, [])

    def error(request):
        return httpx.Response(500, text="nope")

    result = deliver_event(store, "feed.completed", {}, transport=httpx.MockTransport(error))
    assert result == {"delivered": 0, "failed": 1}
    row = store.list_webhook_deliveries()[0]
    assert row["ok"] == 0
    assert row["status_code"] == 500
    assert "nope" in row["error"]

    def offline(request):
        raise httpx.ConnectError("down")

    result = deliver_event(store, "feed.completed", {}, transport=httpx.MockTransport(offline))
    assert result == {"delivered": 0, "failed": 1}
    row = store.list_webhook_deliveries()[0]
    assert row["status_code"] is None
    assert "down" in row["error"]


def test_no_webhooks(tmp_path):
    store = Store(tmp_path / "hooks.db")
    assert deliver_event(store, "sync.completed", {}) == {"delivered": 0, "failed": 0}
