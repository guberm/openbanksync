"""MCP server exposing OpenBankSync data and sync to AI agents (stdio + Streamable HTTP)."""

from __future__ import annotations

import contextvars
import json
import time
from datetime import datetime, timezone
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import __version__
from .auth import require_scope
from .config import Settings
from .enrich import run_enrichments
from .feeds import run_feed as execute_feed
from .store import Store, make_setup_token
from .sync import sync_all, sync_and_record

_request_store: contextvars.ContextVar[Store | None] = contextvars.ContextVar("obs_request_store", default=None)


def set_request_store(store: Store) -> contextvars.Token:
    return _request_store.set(store)


def reset_request_store(token: contextvars.Token) -> None:
    _request_store.reset(token)


def _store() -> Store:
    store = _request_store.get()
    if store is not None:
        return store
    return Store(Settings.from_env().database_path)


def _parse_ts(value: str | int | float | None, end: bool = False) -> int | None:
    """Accept unix seconds, ISO date (YYYY-MM-DD) or ISO datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if text.lstrip("-").isdigit():
        return int(text)
    try:
        if len(text) == 10:
            dt = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            return int(dt.timestamp()) + (86400 if end else 0)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError as exc:
        raise ValueError(f"invalid date: {value!r} (use YYYY-MM-DD or unix seconds)") from exc


def server_info() -> dict[str, Any]:
    """Describe this OpenBankSync server and what it holds."""
    require_scope("read")
    settings = Settings.from_env()
    store = _store()
    return {
        "name": "OpenBankSync",
        "version": __version__,
        "public_base_url": settings.public_base_url,
        "connections": len(store.list_connections()),
        "accounts": len(store.list_accounts()),
        "mode": "read tools plus sync, feeds, enrichment and setup-token creation",
    }


def list_connections() -> list[dict[str, Any]]:
    """List connected financial institutions and their status."""
    require_scope("read")
    return [
        {
            "id": c["id"],
            "name": c["name"],
            "institution_name": c["institution_name"],
            "domain": c["institution_domain"],
            "provider": c["provider"],
            "status": c["status"],
            "last_sync_at": c.get("last_sync_at"),
        }
        for c in _store().list_connections()
    ]


def list_accounts(connection_id: str | None = None) -> list[dict[str, Any]]:
    """List accounts with balances. Optionally filter by connection id."""
    require_scope("read")
    accounts = _store().list_accounts()
    if connection_id:
        accounts = [a for a in accounts if a["connection_id"] == connection_id]
    return [
        {
            "id": a["id"],
            "connection_id": a["connection_id"],
            "name": a["name"],
            "currency": a["currency"],
            "type": a["account_type"],
            "mask": a["mask"],
            "balance": a["balance"],
            "available_balance": a["available_balance"],
            "balance_date": a["balance_date"],
        }
        for a in accounts
    ]


def get_balances(account_id: str | None = None) -> list[dict[str, Any]]:
    """Latest balances per account (ledger and available)."""
    require_scope("read")
    accounts = _store().list_accounts()
    if account_id:
        accounts = [a for a in accounts if a["id"] == account_id]
    return [
        {
            "account_id": a["id"],
            "name": a["name"],
            "currency": a["currency"],
            "balance": a["balance"],
            "available_balance": a["available_balance"],
            "balance_date": a["balance_date"],
        }
        for a in accounts
    ]


def get_transactions(
    account_id: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    include_pending: bool = False,
    limit: int = 100,
    category: str | None = None,
    search: str | None = None,
    include_excluded: bool = True,
) -> list[dict[str, Any]]:
    """Read transactions, newest first. Dates accept YYYY-MM-DD or unix seconds."""
    require_scope("read")
    store = _store()
    accounts = store.list_accounts()
    if account_id:
        account_ids = [account_id]
    else:
        account_ids = [a["id"] for a in accounts]
    names = {a["id"]: a["name"] for a in accounts}
    rows = store.list_transactions(
        account_ids,
        start=_parse_ts(start_date),
        end=_parse_ts(end_date, end=True),
        include_pending=include_pending,
        limit=limit,
        category=category,
        search=search,
        include_excluded=include_excluded,
    )
    return [
        {
            "id": t["id"],
            "account_id": t["account_id"],
            "account": names.get(t["account_id"]),
            "amount": t["amount"],
            "date": datetime.fromtimestamp(int(t["transacted_at"] or t["posted"] or 0), timezone.utc).strftime("%Y-%m-%d"),
            "description": t["description"],
            "payee": t["payee"],
            "memo": t["memo"],
            "pending": bool(t["pending"]),
            "category": t.get("category"),
            "tags": json.loads(t["tags"]) if t.get("tags") else [],
            "transfer_group": t.get("transfer_group"),
        }
        for t in rows
    ]


def sync_now(provider: str = "file", file_path: str | None = None) -> dict[str, Any]:
    """Pull fresh data from a provider into the local store (file, plaid, mx, simplefin, or all)."""
    require_scope("sync")
    store = _store()
    if provider == "all":
        results = sync_all(store)
        return {"provider": "all", "results": results, "at": int(time.time())}
    kwargs: dict[str, Any] = {}
    if file_path:
        kwargs["path"] = file_path
    run = sync_and_record(store, provider, **kwargs)
    run["at"] = int(time.time())
    return run


def create_setup_token(label: str = "OpenBankSync MCP", account_ids: list[str] | None = None) -> dict[str, Any]:
    """Create a new SimpleFIN access and return its one-time setup token."""
    require_scope("tokens")
    settings = Settings.from_env()
    store = _store()
    created = store.create_access(label, account_ids)
    claim_url = f"{settings.public_base_url}/simplefin/claim/{created['token']}"
    return {
        "access_id": created["access_id"],
        "setup_token": make_setup_token(claim_url),
        "claim_url": claim_url,
        "note": "The setup token can be claimed once. Store it securely.",
    }


def list_institutions() -> list[dict[str, Any]]:
    """List connected institutions (provider-agnostic catalog) with account counts."""
    require_scope("read")
    return _store().list_institutions()


def get_sync_runs(limit: int = 20) -> list[dict[str, Any]]:
    """Recent sync history for all providers, newest first."""
    require_scope("read")
    return _store().list_sync_runs(limit=limit)


def list_feeds() -> list[dict[str, Any]]:
    """List configured feeds (exports to csv/jsonl/webhook)."""
    require_scope("read")
    return [
        {
            "id": f["id"],
            "name": f["name"],
            "destination": f["destination"],
            "enabled": f["enabled"],
            "schedule_minutes": f["schedule_minutes"],
            "last_run_at": f["last_run_at"],
        }
        for f in _store().list_feeds()
    ]


def run_feed(feed_id: str, full: bool = False) -> dict[str, Any]:
    """Run a feed now by id. `full=True` re-exports all matching transactions."""
    require_scope("feeds")
    store = _store()
    feed = store.get_feed(feed_id)
    if feed is None:
        raise ValueError(f"unknown feed: {feed_id}")
    return execute_feed(store, feed, full=full)


def enrich_now() -> dict[str, int]:
    """Re-run rules, duplicate screen and transfer matching on stored transactions."""
    require_scope("sync")
    return run_enrichments(_store())


def create_api_key(label: str = "MCP key", scopes: list[str] | None = None) -> dict[str, Any]:
    """Create a remote MCP API key. The plaintext key is returned only once."""
    require_scope("admin")
    return _store().create_api_key(label, scopes)


TOOLS = [
    server_info,
    list_connections,
    list_accounts,
    get_balances,
    get_transactions,
    sync_now,
    create_setup_token,
    list_institutions,
    get_sync_runs,
    list_feeds,
    run_feed,
    enrich_now,
    create_api_key,
]


def build_server() -> MCPServer:
    server = MCPServer("openbanksync", version=__version__)
    for fn in TOOLS:
        server.tool()(fn)
    return server


mcp = build_server()


def build_http_app():
    """Return (Starlette app serving /mcp, session manager) for the FastAPI parent app."""
    server = build_server()
    sub_app = server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        host="0.0.0.0",
    )
    return sub_app, server.session_manager


def run() -> None:
    mcp.run()


if __name__ == "__main__":
    run()
