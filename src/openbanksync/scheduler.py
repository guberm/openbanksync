"""In-process scheduler tick: sync due providers and run due feeds."""

from __future__ import annotations

import threading
from typing import Any

import httpx

from .config import Settings
from .feeds import run_feed
from .store import Store, now
from .sync import AUTO_PROVIDERS, provider_configured, sync_and_record


def due_feeds(store: Store, ts: int | None = None) -> list[dict[str, Any]]:
    ts = ts or now()
    due = []
    for feed in store.list_feeds():
        if not feed["enabled"] or not feed["schedule_minutes"]:
            continue
        last = feed.get("last_run_at")
        if last is None or ts - int(last) >= int(feed["schedule_minutes"]) * 60:
            due.append(feed)
    return due


def run_tick(
    store: Store,
    settings: Settings,
    ts: int | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """One scheduler pass: sync providers due by interval, then feeds due by schedule."""
    ts = ts or now()
    result: dict[str, Any] = {"synced": {}, "feeds": []}
    interval = settings.sync_interval_minutes * 60
    if interval > 0:
        for name in AUTO_PROVIDERS:
            if not provider_configured(store, name):
                continue
            last_run = store.last_sync_run(name)
            if last_run is not None and ts - int(last_run["started_at"]) < interval:
                continue
            try:
                result["synced"][name] = sync_and_record(store, name, transport=transport)
            except Exception as exc:  # noqa: BLE001 - reported per provider
                result["synced"][name] = {"provider": name, "status": "error", "error": str(exc)}
    for feed in due_feeds(store, ts):
        result["feeds"].append(run_feed(store, feed, transport=transport))
    return result


def scheduler_loop(settings: Settings, stop: threading.Event, interval: float = 60.0) -> None:
    """Background loop used by the HTTP server when OPENBANKSYNC_SCHEDULER=1."""
    while not stop.is_set():
        try:
            store = Store(settings.database_path)
            try:
                run_tick(store, settings)
            finally:
                store.close()
        except Exception:  # noqa: BLE001 - keep the scheduler alive
            pass
        stop.wait(interval)
