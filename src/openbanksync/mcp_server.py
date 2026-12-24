"""MCP server (stdio) exposing OpenBankSync data and sync to AI agents."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from mcp.server.mcpserver import MCPServer

from .config import Settings
from .store import Store, make_setup_token
from .sync import sync_provider

mcp = MCPServer("openbanksync")


def _store() -> Store:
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


@mcp.tool()
def server_info() -> dict[str, Any]:
    """Describe this OpenBankSync server and what it holds."""
    settings = Settings.from_env()
    store = _store()
    return {
        "name": "OpenBankSync",
        "version": "0.1.0",
        "public_base_url": settings.public_base_url,
        "connections": len(store.list_connections()),
        "accounts": len(store.list_accounts()),
        "mode": "read-only tools plus sync and setup-token creation",
    }


@mcp.tool()
def list_connections() -> list[dict[str, Any]]:
    """List connected financial institutions and their status."""
    return [
        {
            "id": c["id"],
            "name": c["name"],
            "institution_name": c["institution_name"],
            "domain": c["institution_domain"],
            "provider": c["provider"],
            "status": c["status"],
        }
        for c in _store().list_connections()
    ]


@mcp.tool()
def list_accounts(connection_id: str | None = None) -> list[dict[str, Any]]:
    """List accounts with balances. Optionally filter by connection id."""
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
            "balance": a["balance"],
            "available_balance": a["available_balance"],
            "balance_date": a["balance_date"],
        }
        for a in accounts
    ]


@mcp.tool()
def get_balances(account_id: str | None = None) -> list[dict[str, Any]]:
    """Latest balances per account (ledger and available)."""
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


@mcp.tool()
def get_transactions(
    account_id: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    include_pending: bool = False,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Read transactions, newest first. Dates accept YYYY-MM-DD or unix seconds."""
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
        }
        for t in rows
    ]


@mcp.tool()
def sync_now(provider: str = "file", file_path: str | None = None) -> dict[str, Any]:
    """Pull fresh data from a provider into the local store (default: file import)."""
    kwargs: dict[str, Any] = {}
    if file_path:
        kwargs["path"] = file_path
    counts = sync_provider(_store(), provider, **kwargs)
    return {"provider": provider, "synced": counts, "at": int(time.time())}


@mcp.tool()
def create_setup_token(label: str = "OpenBankSync MCP", account_ids: list[str] | None = None) -> dict[str, Any]:
    """Create a new SimpleFIN access and return its one-time setup token."""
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


def run() -> None:
    mcp.run()


if __name__ == "__main__":
    run()
