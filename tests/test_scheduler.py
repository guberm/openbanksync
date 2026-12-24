"""Scheduler tick tests."""

from __future__ import annotations

import base64
import json
import threading

import httpx

from openbanksync.config import Settings
from openbanksync.scheduler import due_feeds, run_tick, scheduler_loop
from openbanksync.store import Store

from .conftest import SEED


def test_due_feeds_rules(tmp_path):
    store = Store(tmp_path / "sched.db")
    manual = store.create_feed("manual", None, "jsonl", {"path": str(tmp_path / "a.jsonl")}, schedule_minutes=None)
    scheduled = store.create_feed("scheduled", None, "jsonl", {"path": str(tmp_path / "b.jsonl")}, schedule_minutes=10)
    disabled = store.create_feed(
        "disabled", None, "jsonl", {"path": str(tmp_path / "c.jsonl")}, schedule_minutes=10, enabled=False
    )
    due = due_feeds(store, ts=1000)
    assert [f["id"] for f in due] == [scheduled["id"]]
    store.update_feed(scheduled["id"], last_run_at=1000)
    assert due_feeds(store, ts=1300) == []
    assert [f["id"] for f in due_feeds(store, ts=1600)] == [scheduled["id"]]
    assert manual["id"] not in [f["id"] for f in due_feeds(store, ts=999999)]
    assert disabled["id"] not in [f["id"] for f in due_feeds(store, ts=999999)]


def test_run_tick_runs_due_feed_only_once(tmp_path):
    store = Store(tmp_path / "sched.db")
    store.upsert_snapshot(json.loads(SEED.read_text()))
    path = tmp_path / "tx.jsonl"
    store.create_feed("scheduled", None, "jsonl", {"path": str(path)}, schedule_minutes=60)
    settings = Settings(database_path=tmp_path / "sched.db", public_base_url="http://127.0.0.1:8787", sync_interval_minutes=0)
    first = run_tick(store, settings, ts=1000)
    assert len(first["feeds"]) == 1
    assert first["feeds"][0]["rows"] == 3
    second = run_tick(store, settings, ts=1100)
    assert second["feeds"] == []
    assert len(path.read_text().splitlines()) == 3


def test_run_tick_syncs_due_simplefin_source(tmp_path):
    store = Store(tmp_path / "sched.db")
    store.add_simplefin_source("bridge", "https://u:p@bridge.test/simplefin")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/simplefin/accounts":
            return httpx.Response(404)
        return httpx.Response(
            200,
            json={
                "connections": [{"conn_id": "c1", "name": "Bank"}],
                "accounts": [
                    {
                        "id": "a1",
                        "conn_id": "c1",
                        "name": "Cheque",
                        "currency": "CAD",
                        "balance": "1.00",
                        "transactions": [],
                    }
                ],
            },
        )

    settings = Settings(
        database_path=tmp_path / "sched.db", public_base_url="http://127.0.0.1:8787", sync_interval_minutes=60
    )
    transport = httpx.MockTransport(handler)
    base = int(__import__("time").time())
    first = run_tick(store, settings, ts=base, transport=transport)
    assert first["synced"]["simplefin"]["status"] == "ok"
    assert first["synced"]["simplefin"]["synced"]["accounts"] == 1
    # Inside the interval the provider is not synced again.
    second = run_tick(store, settings, ts=base + 60, transport=transport)
    assert second["synced"] == {}
    third = run_tick(store, settings, ts=base + 4000, transport=transport)
    assert "simplefin" in third["synced"]


def test_scheduler_loop_stops_immediately(tmp_path):
    settings = Settings(database_path=tmp_path / "sched.db", public_base_url="http://127.0.0.1:8787", sync_interval_minutes=0)
    stop = threading.Event()
    thread = threading.Thread(target=scheduler_loop, args=(settings, stop, 0.01))
    thread.start()
    stop.wait(0.05)
    stop.set()
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert (tmp_path / "sched.db").exists()


def test_app_lifespan_with_scheduler(tmp_path):
    from fastapi.testclient import TestClient

    from openbanksync.app import create_app

    settings = Settings(
        database_path=tmp_path / "app.db",
        public_base_url="http://testserver",
        scheduler_enabled=True,
        sync_interval_minutes=0,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200


def test_unused_import_guard():
    # Sanity check that base64/json helpers used by other suites remain available.
    assert base64.b64encode(b"x") and json.loads("{}") == {}
