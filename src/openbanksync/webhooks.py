"""Outbound webhook delivery with HMAC-SHA256 signatures."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

import httpx

from .store import Store, now


def sign_payload(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def deliver_event(
    store: Store,
    event: str,
    data: dict[str, Any],
    transport: httpx.BaseTransport | None = None,
    timeout: float = 10.0,
) -> dict[str, int]:
    """POST an event to every enabled webhook subscribed to it (or to all events)."""
    hooks = [
        hook
        for hook in store.list_webhooks()
        if hook["enabled"] and (not hook["events"] or event in hook["events"])
    ]
    if not hooks:
        return {"delivered": 0, "failed": 0}
    body = json.dumps({"event": event, "data": data, "at": now()}).encode()
    delivered = 0
    failed = 0
    for hook in hooks:
        headers = {"Content-Type": "application/json", "X-OpenBankSync-Event": event}
        if hook.get("secret"):
            headers["X-OpenBankSync-Signature"] = sign_payload(hook["secret"], body)
        try:
            with httpx.Client(timeout=timeout, transport=transport) as client:
                response = client.post(hook["url"], content=body, headers=headers)
            ok = 200 <= response.status_code < 300
            store.record_webhook_delivery(
                hook["id"], event, response.status_code, ok, None if ok else response.text[:200]
            )
        except httpx.HTTPError as exc:
            ok = False
            store.record_webhook_delivery(hook["id"], event, None, False, str(exc))
        if ok:
            delivered += 1
        else:
            failed += 1
    return {"delivered": delivered, "failed": failed}
