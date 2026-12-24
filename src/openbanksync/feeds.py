"""Feeds: export account transactions to files or webhooks on a schedule."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from .providers.base import ProviderError
from .store import Store, now
from .webhooks import deliver_event, sign_payload

DEFAULT_FIELDS = [
    "id",
    "date",
    "amount",
    "description",
    "payee",
    "memo",
    "account_id",
    "account_name",
    "currency",
    "category",
    "tags",
    "pending",
    "transfer_group",
]

DESTINATIONS = ("jsonl", "csv", "webhook")


def _date(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(int(ts), timezone.utc).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError):
        return ""


def build_rows(store: Store, feed: dict[str, Any], since: int = 0) -> list[dict[str, Any]]:
    """Select transactions updated after `since` and map them to feed columns."""
    accounts = {a["id"]: a for a in store.list_accounts()}
    account_ids = feed["account_ids"] or list(accounts.keys())
    transactions = store.list_transactions(
        account_ids,
        include_pending=False,
        include_excluded=False,
        updated_since=since or None,
        order="asc",
    )
    rows: list[dict[str, Any]] = []
    field_map: dict[str, str] | None = feed.get("field_map")
    for tx in transactions:
        account = accounts.get(tx["account_id"], {})
        tags = json.loads(tx["tags"]) if tx.get("tags") else []
        base: dict[str, Any] = {
            "id": tx["id"],
            "date": _date(tx.get("transacted_at") or tx.get("posted")),
            "transacted_at": tx.get("transacted_at"),
            "posted": tx.get("posted"),
            "amount": tx.get("amount"),
            "description": tx.get("description"),
            "payee": tx.get("payee"),
            "memo": tx.get("memo"),
            "account_id": tx["account_id"],
            "account_name": account.get("name"),
            "currency": account.get("currency"),
            "category": tx.get("category"),
            "tags": tags,
            "pending": bool(tx.get("pending")),
            "transfer_group": tx.get("transfer_group"),
            "duplicate_of": tx.get("duplicate_of"),
        }
        if field_map:
            rows.append({out_key: base.get(source_key) for out_key, source_key in field_map.items()})
        else:
            rows.append({field: base.get(field) for field in DEFAULT_FIELDS})
    return rows


def _csv_value(value: Any) -> Any:
    if isinstance(value, (list, dict)):
        return ";".join(str(v) for v in value) if isinstance(value, list) else json.dumps(value)
    if value is None:
        return ""
    return value


def _append_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    exists = path.exists() and path.stat().st_size > 0
    fieldnames: list[str]
    if exists:
        with path.open("r", newline="", encoding="utf-8") as fh:
            fieldnames = next(csv.reader(fh), list(rows[0].keys()) if rows else [])
    else:
        fieldnames = list(rows[0].keys())
    with path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        if not exists:
            writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(row.get(key)) for key in fieldnames})


def _append_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, default=str) + "\n")


def run_feed(
    store: Store,
    feed: dict[str, Any],
    full: bool = False,
    transport: httpx.BaseTransport | None = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Run one feed and record a feed_runs row. Does not re-deliver on failure."""
    feed_id = feed["id"]
    started = now()
    since = 0 if full else int(feed.get("last_run_at") or 0)
    rows = build_rows(store, feed, since=since)
    destination = feed["destination"]
    config = feed.get("config") or {}
    try:
        if destination == "jsonl":
            path = config.get("path")
            if not path:
                raise ProviderError("jsonl feed needs config.path")
            if rows:
                _append_jsonl(Path(path), rows)
        elif destination == "csv":
            path = config.get("path")
            if not path:
                raise ProviderError("csv feed needs config.path")
            if rows:
                _append_csv(Path(path), rows)
        elif destination == "webhook":
            url = config.get("url")
            if not url:
                raise ProviderError("webhook feed needs config.url")
            if rows:
                body = json.dumps({"feed_id": feed_id, "feed": feed["name"], "count": len(rows), "rows": rows}).encode()
                headers = {"Content-Type": "application/json", "X-OpenBankSync-Event": "feed"}
                secret = config.get("secret") or ""
                if secret:
                    headers["X-OpenBankSync-Signature"] = sign_payload(str(secret), body)
                with httpx.Client(timeout=timeout, transport=transport) as client:
                    response = client.post(str(url), content=body, headers=headers)
                if not 200 <= response.status_code < 300:
                    raise ProviderError(f"feed webhook returned HTTP {response.status_code}")
        else:
            raise ProviderError(f"unknown feed destination: {destination}")
    except Exception as exc:  # noqa: BLE001 - recorded for the feed run history
        store.record_feed_run(feed_id, started, "error", 0, str(exc))
        return {"feed_id": feed_id, "status": "error", "rows": 0, "error": str(exc), "destination": destination}

    store.record_feed_run(feed_id, started, "ok", len(rows))
    store.update_feed(feed_id, last_run_at=started)
    event_result = {"delivered": 0, "failed": 0}
    if rows:
        event_result = deliver_event(
            store,
            "feed.completed",
            {"feed_id": feed_id, "feed": feed["name"], "rows": len(rows), "destination": destination},
            transport=transport,
            timeout=timeout,
        )
    return {
        "feed_id": feed_id,
        "status": "ok",
        "rows": len(rows),
        "destination": destination,
        "webhooks": event_result,
    }
