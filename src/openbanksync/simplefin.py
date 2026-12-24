"""SimpleFIN-compatible HTTP API: /info, /create, /claim/{token}, /accounts."""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse

from .store import Store

router = APIRouter(prefix="/simplefin", tags=["simplefin"])


def _store(request: Request) -> Store:
    return request.app.state.store


def _settings(request: Request):
    return request.app.state.settings


@router.get("/info")
def info() -> PlainTextResponse:
    """Protocol versions this server speaks."""
    return PlainTextResponse("1\n2")


@router.get("/create")
def create(request: Request) -> RedirectResponse:
    """Where SimpleFIN clients send people who need a setup token."""
    return RedirectResponse(url=_settings(request).public_base_url + "/ui", status_code=302)


@router.post("/claim/{token}")
def claim(token: str, request: Request) -> Response:
    """Exchange a one-time setup token for an Access URL (plain text)."""
    result = _store(request).claim_setup_token(token)
    if result is None:
        return PlainTextResponse(
            "Forbidden: setup token is invalid, expired, or already claimed",
            status_code=403,
        )
    parts = urlsplit(_settings(request).public_base_url)
    host = parts.hostname or "127.0.0.1"
    if parts.port:
        host = f"{host}:{parts.port}"
    base_path = parts.path.rstrip("/")
    access_url = (
        f"{parts.scheme}://{quote(result['access_id'], safe='')}:{quote(result['secret'], safe='')}"
        f"@{host}{base_path}/simplefin"
    )
    return PlainTextResponse(access_url)


def _basic_auth(request: Request) -> tuple[str, str] | None:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("basic "):
        return None
    try:
        raw = base64.b64decode(header.split(" ", 1)[1].strip()).decode()
    except (binascii.Error, UnicodeDecodeError):
        return None
    if ":" not in raw:
        return None
    access_id, secret = raw.split(":", 1)
    return access_id, secret


def _denied() -> JSONResponse:
    body = {
        "accounts": [],
        "connections": [],
        "errors": ["Access denied"],
        "errlist": [{"code": "gen.auth", "msg": "Access denied"}],
    }
    return JSONResponse(body, status_code=403)


def _int_param(request: Request, name: str) -> int | None:
    value = request.query_params.get(name)
    if value in (None, ""):
        return None
    try:
        return int(value)
    except ValueError:
        return None


@router.get("/accounts")
def accounts(request: Request) -> Response:
    """Return an Account Set (v1 + v2 superset) for the grant in Basic auth."""
    store = _store(request)
    creds = _basic_auth(request)
    if creds is None:
        return _denied()
    access = store.verify_basic(*creds)
    if access is None:
        return _denied()

    scope: list[str] | None = None
    if access.get("scope_account_ids"):
        try:
            scope = json.loads(access["scope_account_ids"])
        except ValueError:
            scope = []

    requested = request.query_params.getlist("account")
    if requested:
        allowed = set(scope) if scope is not None else None
        selected_ids = [a for a in requested if allowed is None or a in allowed]
    else:
        selected_ids = [a["id"] for a in store.list_accounts(scope)]

    start = _int_param(request, "start-date")
    end = _int_param(request, "end-date")
    include_pending = request.query_params.get("pending") in ("1", "true", "yes")
    balances_only = request.query_params.get("balances-only") in ("1", "true", "yes")

    conns = {c["id"]: c for c in store.list_connections()}
    account_rows = {a["id"]: a for a in store.list_accounts(scope)}
    selected = [account_rows[i] for i in selected_ids if i in account_rows]

    transactions: dict[str, list[dict[str, Any]]] = {}
    if not balances_only:
        for tx in store.list_transactions(selected_ids, start=start, end=end, include_pending=include_pending):
            transactions.setdefault(tx["account_id"], []).append(tx)

    out_accounts: list[dict[str, Any]] = []
    used_connections: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    errlist: list[dict[str, Any]] = []

    for acct in selected:
        conn = conns.get(acct["connection_id"], {})
        conn_id = acct["connection_id"]
        org_id = conn.get("institution_id") or conn_id
        org_name = conn.get("institution_name") or conn.get("name") or "Unknown institution"
        org = {
            "id": org_id,
            "name": org_name,
            "sfin-url": conn.get("institution_url") or "",
            "domain": conn.get("institution_domain") or "",
            "url": conn.get("institution_url") or "",
        }
        item: dict[str, Any] = {
            "id": acct["id"],
            "name": acct["name"],
            "currency": acct["currency"],
            "balance": acct["balance"] if acct["balance"] is not None else "0",
            "available-balance": acct["available_balance"],
            "balance-date": acct["balance_date"],
            "org": org,
            "conn_id": conn_id,
            "holdings": [],
        }
        if not balances_only:
            item["transactions"] = [
                {
                    "id": tx["id"],
                    "posted": 0 if tx["pending"] else int(tx["transacted_at"] or tx["posted"] or 0),
                    "amount": tx["amount"],
                    "description": tx["description"],
                    "payee": tx["payee"] or tx["description"] or "Unknown",
                    "memo": tx["memo"] or "",
                    "transacted_at": int(tx["transacted_at"] or tx["posted"] or 0),
                    "pending": bool(tx["pending"]),
                }
                for tx in transactions.get(acct["id"], [])
            ]
        out_accounts.append(item)

        if conn_id not in used_connections:
            used_connections[conn_id] = {
                "conn_id": conn_id,
                "name": conn.get("name") or org_name,
                "org_id": org_id,
                "org_name": org_name,
                "org_url": conn.get("institution_url") or "",
                "sfin_url": conn.get("institution_url") or "",
            }
            if conn.get("status") != "good":
                msg = f"Connection to {org_name} may need attention"
                errors.append(msg)
                code = "con.auth" if conn.get("status") == "requires_reauth" else "act.failed"
                errlist.append({"code": code, "msg": msg, "conn_id": conn_id})

    for conn_id, conn in conns.items():
        if conn_id in used_connections or conn.get("status") == "good":
            continue
        org_id = conn.get("institution_id") or conn_id
        org_name = conn.get("institution_name") or conn.get("name") or "Unknown institution"
        used_connections[conn_id] = {
            "conn_id": conn_id,
            "name": conn.get("name") or org_name,
            "org_id": org_id,
            "org_name": org_name,
            "org_url": conn.get("institution_url") or "",
            "sfin_url": conn.get("institution_url") or "",
        }
        msg = f"Connection to {org_name} may need attention"
        errors.append(msg)
        code = "con.auth" if conn.get("status") == "requires_reauth" else "act.failed"
        errlist.append({"code": code, "msg": msg, "conn_id": conn_id})

    body = {
        "accounts": out_accounts,
        "connections": list(used_connections.values()),
        "errors": errors,
        "errlist": errlist,
    }
    return JSONResponse(body)
