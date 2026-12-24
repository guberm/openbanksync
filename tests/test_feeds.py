"""Feed export tests (jsonl, csv, webhook) and feed run history."""

from __future__ import annotations

import csv
import json

import httpx

from openbanksync.feeds import build_rows, run_feed
from openbanksync.store import Store
from openbanksync.webhooks import sign_payload

from .conftest import SEED


def seeded(tmp_path):
    store = Store(tmp_path / "feeds.db")
    store.upsert_snapshot(json.loads(SEED.read_text()))
    return store


def test_jsonl_feed_incremental_and_full(tmp_path):
    store = seeded(tmp_path)
    path = tmp_path / "out" / "tx.jsonl"
    feed = store.create_feed("export", None, "jsonl", {"path": str(path)})
    result = run_feed(store, feed)
    assert result["status"] == "ok"
    assert result["rows"] == 3
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(lines) == 3
    assert {row["id"] for row in lines} == {"demo_tx_1", "demo_tx_2", "demo_tx_4"}
    assert lines[0]["account_name"] == "Chequing"
    assert lines[0]["date"]

    # Incremental run finds nothing new and does not append.
    feed = store.get_feed(feed["id"])
    second = run_feed(store, feed)
    assert second["rows"] == 0
    assert len(path.read_text().splitlines()) == 3

    # Full run re-exports everything.
    third = run_feed(store, store.get_feed(feed["id"]), full=True)
    assert third["rows"] == 3
    assert len(path.read_text().splitlines()) == 6
    runs = store.list_feed_runs(feed["id"])
    assert [r["status"] for r in runs] == ["ok", "ok", "ok"]
    assert runs[0]["rows"] == 3


def test_csv_feed_with_field_map(tmp_path):
    store = seeded(tmp_path)
    path = tmp_path / "tx.csv"
    feed = store.create_feed(
        "csv-export",
        ["demo_chequing"],
        "csv",
        {"path": str(path)},
        field_map={"date": "date", "amount": "amount", "who": "payee", "tags": "tags"},
    )
    result = run_feed(store, feed)
    assert result["rows"] == 2
    with path.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 2
    by_who = {r["who"]: r for r in rows}
    assert by_who["Employer"] == {"date": "2026-12-22", "amount": "2500.00", "who": "Employer", "tags": ""}
    assert set(by_who) == {"Employer", "Coffee Shop"}
    # Appending to an existing CSV keeps the header.
    run_feed(store, store.get_feed(feed["id"]), full=True)
    header = path.read_text().splitlines()[0]
    assert header == "date,amount,who,tags"
    assert len(path.read_text().splitlines()) == 5


def test_webhook_feed_signature(tmp_path):
    store = seeded(tmp_path)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    feed = store.create_feed(
        "hook",
        None,
        "webhook",
        {"url": "https://hook.test/feed", "secret": "s3"},
        field_map={"id": "id", "amount": "amount"},
    )
    result = run_feed(store, feed, transport=httpx.MockTransport(handler))
    assert result["status"] == "ok"
    assert result["rows"] == 3
    assert len(seen) == 1
    request = seen[0]
    assert request.headers["x-openbanksync-signature"] == sign_payload("s3", request.content)
    body = json.loads(request.content)
    assert body["feed_id"] == feed["id"]
    assert body["count"] == 3
    assert body["rows"][0] == {"id": "demo_tx_1", "amount": "-12.34"}


def test_feed_completed_event_webhook(tmp_path):
    store = seeded(tmp_path)
    store.create_webhook("listener", "https://hook.test/event", None, ["feed.completed"])
    path = tmp_path / "tx.jsonl"
    feed = store.create_feed("export", ["demo_visa"], "jsonl", {"path": str(path)})
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200)

    result = run_feed(store, feed, transport=httpx.MockTransport(handler))
    assert result["status"] == "ok"
    assert len(calls) == 1
    assert json.loads(calls[0].content)["event"] == "feed.completed"
    assert store.list_webhook_deliveries()[0]["ok"] == 1


def test_feed_errors_do_not_advance_cursor(tmp_path):
    store = seeded(tmp_path)
    missing = store.create_feed("missing-path", None, "csv", {})
    result = run_feed(store, missing)
    assert result["status"] == "error"
    assert "config.path" in result["error"]
    assert store.get_feed(missing["id"])["last_run_at"] is None
    assert store.list_feed_runs(missing["id"])[0]["status"] == "error"

    bad_dest = store.create_feed("bad-dest", None, "carrier-pigeon", {})
    assert run_feed(store, bad_dest)["status"] == "error"

    no_url = store.create_feed("no-url", None, "webhook", {})
    assert run_feed(store, no_url)["status"] == "error"

    def fail(request):
        return httpx.Response(500, text="nope")

    hook = store.create_feed("bad-hook", None, "webhook", {"url": "https://hook.test/x"})
    result = run_feed(store, hook, transport=httpx.MockTransport(fail))
    assert result["status"] == "error"
    assert "HTTP 500" in result["error"]
    assert store.get_feed(hook["id"])["last_run_at"] is None


def test_build_rows_with_excluded_and_pending(tmp_path):
    store = seeded(tmp_path)
    store.update_transaction("demo_tx_1", excluded=1)
    rows = build_rows(store, {"account_ids": None, "field_map": None}, since=0)
    assert "demo_tx_1" not in {r["id"] for r in rows}
    assert "demo_tx_3" not in {r["id"] for r in rows}
    rows = build_rows(store, {"account_ids": ["demo_chequing"], "field_map": {"id": "id"}}, since=0)
    assert rows == [{"id": "demo_tx_2"}]
