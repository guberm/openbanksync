"""Server-rendered admin UI: grants, connections, feeds, enrichments, webhooks, API keys."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from typing import Any
from urllib.parse import parse_qs, quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .auth import check_password, make_session, verify_session
from .config import Settings
from .enrich import run_enrichments
from .feeds import DESTINATIONS, run_feed
from .providers import MxError, MxProvider, PlaidError, PlaidProvider, ProviderError
from .store import ALL_SCOPES, Store, make_setup_token
from .sync import sync_and_record
from .ui_assets import BASE_CSS, BASE_JS

router = APIRouter(prefix="/ui", tags=["ui"])

ICONS = {
    "overview": (
        '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/>'
        '<rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>'
    ),
    "accounts": '<path d="M3 7.5h18v12H3z"/><path d="M3 7.5V5a2 2 0 0 1 2-2h12.5A1.5 1.5 0 0 1 19 4.5v3"/><path d="M16.5 13h1.5"/>',
    "add": '<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>',
    "transactions": '<path d="M4 6h16M4 12h16M4 18h10"/><path d="M18 15l2 3-2 3"/>',
    "connections": '<path d="M9.5 14.5l5-5"/><path d="M7.2 10.8l-1.4 1.4a3.5 3.5 0 0 0 5 5l1.4-1.4"/><path d="M16.8 13.2l1.4-1.4a3.5 3.5 0 0 0-5-5l-1.4 1.4"/>',
    "plaid": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18M7 15h4"/>',
    "mx": '<path d="M4 19V9l4-3 4 3 4-3 4 3v10"/><path d="M8 19v-6M12 19v-6M16 19v-6"/>',
    "sources": '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/>',
    "grants": '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M17 3h4v4"/>',
    "feeds": '<path d="M4 11v8a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-8"/><path d="M8 11V7a4 4 0 0 1 8 0v4M3 11h18"/>',
    "rules": '<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>',
    "webhooks": '<path d="M8 12a4 4 0 1 0 8 0 4 4 0 1 0-8 0"/><path d="M12 3v4M4.5 19l3.5-2M19.5 19L16 17"/>',
    "keys": '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M17 3h4v4M14 6l3 3"/>',
    "sync": '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>',
    "signout": '<path d="M10 5H5a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h5"/><path d="M14 8l4 4-4 4M8 12h10"/>',
}

NAV_GROUPS = [
    (
        "Operate",
        [
            ("/ui", "Overview", "overview"),
            ("/ui/accounts", "Accounts", "accounts"),
            ("/ui/add", "Add accounts", "add"),
            ("/ui/transactions", "Transactions", "transactions"),
            ("/ui/connections", "Connections", "connections"),
            ("/ui/plaid", "Plaid", "plaid"),
            ("/ui/mx", "MX", "mx"),
            ("/ui/sources", "SimpleFIN sources", "sources"),
        ],
    ),
    (
        "Automate",
        [
            ("/ui/grants", "Grants", "grants"),
            ("/ui/feeds", "Feeds", "feeds"),
            ("/ui/rules", "Rules", "rules"),
            ("/ui/webhooks", "Webhooks", "webhooks"),
        ],
    ),
    (
        "Developers",
        [
            ("/ui/keys", "API keys", "keys"),
            ("/ui/sync", "Sync history", "sync"),
        ],
    ),
]

PAGE_SUBTITLES = {
    "Overview": "Your bridge at a glance, with recent sync activity and account balances.",
    "Accounts": "Every account currently visible through OpenBankSync.",
    "Add accounts": "Choose how new banks and accounts should reach your bridge.",
    "Transactions": "Search and filter the transactions stored in your local database.",
    "Connections": "Institution connections, their status, and available sync actions.",
    "Plaid": "Connect US and Canadian institutions through Plaid Link.",
    "MX": "Connect US and Canadian institutions through MX Connect.",
    "SimpleFIN sources": "Chain another SimpleFIN server, such as BankSync or SimpleFIN Bridge.",
    "Grants": "Create and manage SimpleFIN access for Sure and other client apps.",
    "Feeds": "Export transactions to files or signed webhooks.",
    "Rules": "Categorize, tag, exclude, and match transactions after every sync.",
    "Webhooks": "Send signed event notifications to your own endpoints.",
    "API keys": "Keys for remote MCP clients using the OpenBankSync endpoint.",
    "Sync history": "Recent provider sync runs and their results.",
}

STATUS_TONES = {
    "good": "good",
    "ok": "good",
    "completed": "good",
    "active": "good",
    "requires_reauth": "danger",
    "error": "danger",
    "failed": "danger",
    "running": "warn",
    "pending": "warn",
    "revoked": "neutral",
}


def _icon(name: str) -> str:
    return (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{ICONS.get(name, "")}</svg>'
    )


def _badge(text: Any, tone: str = "neutral") -> str:
    return f'<span class="badge {tone}">{escape(str(text))}</span>'


def _status_badge(status: Any) -> str:
    raw = str(status or "unknown")
    tone = STATUS_TONES.get(raw, "neutral")
    return _badge(raw.replace("_", " "), tone)


# --------------------------------------------------------------------- helpers
def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _store(request: Request) -> Store:
    return request.app.state.store


def _session_ok(request: Request) -> bool:
    return verify_session(_settings(request), request.cookies.get("obs_session"))


def _login_redirect(request: Request) -> RedirectResponse:
    return RedirectResponse("/ui/login?next=" + quote(request.url.path), status_code=303)


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


async def _form(request: Request) -> dict[str, list[str]]:
    raw = (await request.body()).decode("utf-8", "replace")
    return parse_qs(raw, keep_blank_values=True)


def _one(form: dict[str, list[str]], key: str, default: str = "") -> str:
    return (form.get(key) or [default])[0].strip()


def _ts(value: Any) -> str:
    if not value:
        return "-"
    try:
        return datetime.fromtimestamp(int(value), timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except (TypeError, ValueError, OSError):
        return str(value)


def _notice(request: Request) -> str:
    error = request.query_params.get("error") or ""
    text = error or request.query_params.get("notice") or ""
    if not text:
        return ""
    cls = "notice error" if error else "notice"
    role = "alert" if error else "status"
    return f'<p class="{cls}" role="{role}">{escape(text)}</p>'


def _nav(request: Request) -> str:
    path = request.url.path
    groups = []
    for heading, links in NAV_GROUPS:
        rendered = []
        for href, label, icon in links:
            active = path == href or (href != "/ui" and path.startswith(href + "/"))
            cls = "nav-link active" if active else "nav-link"
            current = ' aria-current="page"' if active else ""
            rendered.append(f'<a class="{cls}" href="{href}"{current}>{_icon(icon)}<span>{label}</span></a>')
        groups.append(f'<p class="nav-section">{heading}</p>{"".join(rendered)}')
    logout = ""
    if _settings(request).ui_locked:
        logout = f'<form method="post" action="/ui/logout"><button type="submit">{_icon("signout")} Sign out</button></form>'
    return (
        f'<a class="brand" href="/ui"><span class="brand-mark">OB</span>'
        f'<span><span class="brand-name">OpenBankSync</span><span class="brand-sub">Self-hosted bridge</span></span></a>'
        f'<a class="sidebar-cta" href="/ui/add">{_icon("add")} Add accounts</a>'
        f'<nav class="nav" aria-label="Main navigation">{"".join(groups)}</nav>'
        f'<div class="sidebar-foot"><span>Private by design. Your data stays here.</span>{logout}</div>'
    )


def _page(request: Request, title: str, body: str, script: str = "", actions: str = "") -> HTMLResponse:
    if not _session_ok(request):
        return HTMLResponse(
            f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} - OpenBankSync</title><style>{BASE_CSS}</style></head>
<body class="auth-page"><div class="auth-shell">
<a class="auth-brand" href="/"><span class="brand-mark">OB</span><span>OpenBankSync</span></a>
{_notice(request)}
<main class="auth-card">{body}</main>
</div>{script}</body></html>"""
        )
    subtitle = PAGE_SUBTITLES.get(title, "")
    subtitle_html = f'<p class="page-sub">{escape(subtitle)}</p>' if subtitle else ""
    return HTMLResponse(
        f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} - OpenBankSync</title><style>{BASE_CSS}</style></head>
<body><div class="app-shell">
<aside class="sidebar" id="sidebar">{_nav(request)}</aside>
<div class="main-shell">
<header class="mobilebar">
<a class="brand" href="/ui"><span class="brand-mark">OB</span><span class="brand-name">OpenBankSync</span></a>
<button type="button" class="menu-toggle" aria-expanded="false" aria-controls="sidebar">Menu</button>
</header>
<main class="content">
<header class="page-head"><div><h1>{escape(title)}</h1>{subtitle_html}</div><div class="page-actions">{actions}</div></header>
{_notice(request)}
{body}
</main></div></div>{script}<script>{BASE_JS}</script></body></html>"""
    )


# ----------------------------------------------------------------------- login
@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request) -> HTMLResponse:
    settings = _settings(request)
    if not settings.ui_locked:
        return _redirect("/ui")
    nxt = escape(request.query_params.get("next") or "/ui")
    return _page(
        request,
        "Sign in",
        '<h1>Admin sign in</h1><p class="muted">Enter the password configured for this OpenBankSync instance.</p>'
        '<form method="post" action="/ui/login">'
        f'<input type="hidden" name="next" value="{nxt}">'
        '<label for="admin-password">Password</label><input id="admin-password" type="password" name="password" autofocus>'
        '<button type="submit">Sign in</button></form>',
    )


@router.post("/login")
async def login_submit(request: Request) -> Response:
    settings = _settings(request)
    form = await _form(request)
    supplied = _one(form, "password")
    nxt = _one(form, "next", "/ui")
    if not nxt.startswith("/"):
        nxt = "/ui"
    if not check_password(settings, supplied):
        return _redirect("/ui/login?error=" + quote("Wrong password"))
    response = _redirect(nxt)
    response.set_cookie(
        "obs_session",
        make_session(settings),
        max_age=7 * 24 * 3600,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


@router.post("/logout")
def logout() -> Response:
    response = _redirect("/ui/login")
    response.delete_cookie("obs_session", path="/")
    return response


# ------------------------------------------------------------------- dashboard
def _accounts_table(accounts: list[dict[str, Any]], connections: list[dict[str, Any]]) -> str:
    names = {c["id"]: c["name"] for c in connections}
    rows = "".join(
        f"<tr><td><strong>{escape(a['name'])}</strong></td>"
        f"<td>{escape(names.get(a['connection_id'], a['connection_id']))}</td>"
        f"<td>{escape(a['currency'])}</td>"
        f"<td class=\"amount\">{escape(str(a['balance']))}</td></tr>"
        for a in accounts
    )
    if not rows:
        rows = '<tr><td colspan="4"><div class="empty">No accounts yet. <a href="/ui/add">Add an account source</a> to get started.</div></td></tr>'
    return (
        "<table><thead><tr><th>Account</th><th>Connection</th><th>Currency</th>"
        f'<th class="amount">Balance</th></tr></thead><tbody>{rows}</tbody></table>'
    )


def _currency_totals(accounts: list[dict[str, Any]]) -> str:
    totals: dict[str, Decimal] = {}
    for account in accounts:
        currency = account["currency"]
        totals[currency] = totals.get(currency, Decimal("0")) + Decimal(str(account["balance"]))
    return " | ".join(f"{amount:,.2f} {currency}" for currency, amount in sorted(totals.items())) or "-"


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    accounts = store.list_accounts()
    connections = store.list_connections()
    accesses = store.list_accesses()
    feeds = store.list_feeds()
    runs = store.list_sync_runs(limit=8)
    attention = [c for c in connections if c["status"] != "good"]
    last_ok = next((r for r in runs if r["status"] == "ok"), None)
    last_sync = _ts(last_ok["started_at"]) if last_ok else "No syncs yet"
    conn_rows = "".join(
        f"<tr><td><strong>{escape(c['name'])}</strong></td><td>{escape(c['provider'])}</td>"
        f"<td>{_status_badge(c['status'])}</td><td>{escape(_ts(c.get('last_sync_at')))}</td></tr>"
        for c in connections
    ) or '<tr><td colspan="4"><div class="empty">No connections yet. <a href="/ui/add">Add your first source</a>.</div></td></tr>'
    run_rows = "".join(
        f"<tr><td>{escape(_ts(r['started_at']))}</td><td>{escape(r['provider'])}</td>"
        f"<td>{_status_badge(r['status'])}</td>"
        f"<td><code>{escape(json.dumps(r['counts']) if r['counts'] else '{}')}</code></td>"
        f"<td>{escape(r['error'] or '')}</td></tr>"
        for r in runs
    ) or '<tr><td colspan="5"><div class="empty">No sync runs yet.</div></td></tr>'
    actions = (
        '<a class="btn primary" href="/ui/add">Add accounts</a>'
        '<a class="btn secondary" href="/ui/sync">Sync history</a>'
    )
    body = f"""
<div class="stats">
  <div class="stat">
    <div class="stat-label">Total balance</div><div class="stat-value">{_currency_totals(accounts)}</div>
    <div class="stat-note">Across {len(accounts)} accounts</div>
  </div>
  <div class="stat">
    <div class="stat-label">Connections</div><div class="stat-value">{len(connections)}</div>
    <div class="stat-note">{len(attention)} need attention</div>
  </div>
  <div class="stat">
    <div class="stat-label">Last successful sync</div><div class="stat-value small">{escape(last_sync)}</div>
    <div class="stat-note">{len(runs)} recent runs</div>
  </div>
  <div class="stat">
    <div class="stat-label">Access and automation</div><div class="stat-value">{len(accesses)} grants</div>
    <div class="stat-note">{len(feeds)} feeds configured</div>
  </div>
</div>
<h2>Connections</h2>
<table><thead><tr><th>Institution</th><th>Provider</th><th>Status</th><th>Last sync</th></tr></thead><tbody>{conn_rows}</tbody></table>
<h2>Accounts</h2>
{_accounts_table(accounts, connections)}
<h2>Recent sync runs</h2>
<table><thead><tr><th>Started</th><th>Provider</th><th>Status</th><th>Counts</th><th>Error</th></tr></thead><tbody>{run_rows}</tbody></table>
"""
    return _page(request, "Overview", body, actions=actions)


@router.get("/accounts", response_class=HTMLResponse)
def accounts_page(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    accounts = store.list_accounts()
    connections = store.list_connections()
    actions = '<a class="btn primary" href="/ui/add">Add accounts</a>'
    body = f"""
<div class="card">
<div class="stat-label">Total balance</div><div class="stat-value">{_currency_totals(accounts)}</div>
<div class="stat-note">{len(accounts)} accounts visible through {len(connections)} connections</div>
</div>
{_accounts_table(accounts, connections)}
"""
    return _page(request, "Accounts", body, actions=actions)


@router.get("/add", response_class=HTMLResponse)
def add_accounts_page(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    settings = _settings(request)
    store = _store(request)
    configured = bool(settings.plaid_client_id and settings.plaid_secret)
    plaid_status = _badge("Configured" if configured else "Setup needed", "good" if configured else "warn")
    mx_configured = bool(settings.mx_client_id and settings.mx_api_key)
    mx_status = _badge("Configured" if mx_configured else "Setup needed", "good" if mx_configured else "warn")
    sources = store.list_simplefin_sources()
    source_status = _badge(f"{len(sources)} source{'s' if len(sources) != 1 else ''}", "good" if sources else "neutral")
    body = f"""
<p class="lede">New accounts arrive through a provider connection or a local snapshot. Pick the path that matches the bank or server you want to connect.</p>
<div class="option-grid">
  <section class="card option-card">
    <div class="option-icon">{_icon("plaid")}</div>
    <h2>Plaid</h2>
    <p>Connect chequing, savings, and credit card accounts from US and Canadian institutions through Plaid Link.</p>
    <p>{plaid_status}</p>
    <a class="btn primary" href="/ui/plaid">Open Plaid</a>
  </section>
  <section class="card option-card">
    <div class="option-icon">{_icon("mx")}</div>
    <h2>MX</h2>
    <p>Connect institutions that Plaid does not cover, such as MBNA Canada, through the hosted MX Connect widget.</p>
    <p>{mx_status}</p>
    <a class="btn secondary" href="/ui/mx">Open MX</a>
  </section>
  <section class="card option-card">
    <div class="option-icon">{_icon("sources")}</div>
    <h2>SimpleFIN source</h2>
    <p>Chain BankSync, SimpleFIN Bridge, or another OpenBankSync server and inherit its accounts and transactions.</p>
    <p>{source_status}</p>
    <a class="btn secondary" href="/ui/sources">Manage SimpleFIN sources</a>
  </section>
</div>
<section class="card">
  <h2>Import a JSON snapshot</h2>
  <p>Advanced: paste a SimpleFIN-shaped Account Set when you want to load accounts from a file.</p>
  <form method="post" action="/ui/import">
    <label for="snapshot-json">Account Set JSON</label>
    <textarea id="snapshot-json" name="snapshot" placeholder='{{"connections": [], "accounts": []}}'></textarea>
    <button type="submit">Import snapshot</button>
  </form>
</section>
"""
    return _page(request, "Add accounts", body)


@router.post("/import")
async def import_snapshot(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    form = await _form(request)
    raw = _one(form, "snapshot")
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("accounts"), list):
            raise ValueError("snapshot must be a JSON object with an accounts list")
    except ValueError as exc:
        return _redirect("/ui/add?error=" + quote(f"Invalid snapshot: {exc}"))
    counts = _store(request).upsert_snapshot(data, provider="file")
    return _redirect(
        "/ui/accounts?notice="
        + quote(f"Imported snapshot: {counts['accounts']} accounts, {counts['transactions']} transactions")
    )


# ---------------------------------------------------------------------- grants
def _grant_token_block(token: str, claim_url: str, access_id: str) -> str:
    setup_token = make_setup_token(claim_url)
    return (
        f'<div class="card"><h3>Grant ready: {escape(access_id)}</h3>'
        f"<p class='muted'>Copy this setup token now. It can be claimed once.</p>"
        f"<label>Setup token</label><pre>{escape(setup_token)}</pre>"
        f"<label>Claim URL</label><pre>{escape(claim_url)}</pre></div>"
    )


@router.get("/grants", response_class=HTMLResponse)
def grants_page(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    accounts = store.list_accounts()
    accesses = store.list_accesses()
    rows = []
    for access in accesses:
        status = "revoked" if access["revoked_at"] else "active"
        scope = access.get("scope_account_ids") or "all accounts"
        actions = ""
        if not access["revoked_at"]:
            actions = (
                f'<div class="row-actions"><form class="inline" method="post" action="/ui/grants/{escape(access["id"])}/rotate">'
                f'<button type="submit" class="secondary small">Rotate</button></form>'
                f'<form class="inline" method="post" action="/ui/grants/{escape(access["id"])}/revoke">'
                f'<button type="submit" class="danger small">Revoke</button></form></div>'
            )
        rows.append(
            f"<tr><td><code>{escape(access['id'])}</code></td><td><strong>{escape(access['label'] or '')}</strong></td>"
            f"<td>{escape(scope)}</td><td>{_badge(status, 'neutral' if access['revoked_at'] else 'good')}</td>"
            f"<td>{escape(_ts(access['created_at']))}</td><td>{actions}</td></tr>"
        )
    table = "".join(rows) or '<tr><td colspan="6"><div class="empty">No grants yet</div></td></tr>'
    checks = "".join(
        f'<label><input type="checkbox" name="account" value="{escape(a["id"])}"> {escape(a["name"])} '
        f"({escape(a['currency'])} {escape(str(a['balance']))})</label>"
        for a in accounts
    ) or '<p class="muted">No accounts to scope by yet.</p>'
    body = f"""
<h2>Create a grant</h2>
<div class="card"><form method="post" action="/ui/grants/create">
<label for="grant-label">Label</label><input id="grant-label" type="text" name="label" placeholder="Sure">
<p class="muted">Leave every account unchecked to grant access to all accounts (including future ones).</p>
<div class="check-grid">{checks}</div>
<p><button type="submit">Create setup token</button></p></form></div>
<h2>Grants</h2><table><thead><tr><th>ID</th><th>Label</th><th>Scope</th><th>Status</th><th>Created</th><th>Actions</th></tr></thead><tbody>{table}</tbody></table>
"""
    return _page(request, "Grants", body)


@router.post("/grants/create")
async def grant_create(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    settings = _settings(request)
    store = _store(request)
    form = await _form(request)
    label = _one(form, "label") or None
    scope = [a for a in form.get("account", []) if a]
    created = store.create_access(label, scope or None)
    claim_url = f"{settings.public_base_url}/simplefin/claim/{created['token']}"
    body = _grant_token_block(created["token"], claim_url, created["access_id"])
    body += '<p><a href="/ui/grants">Back to grants</a></p>'
    return _page(request, "Grant created", body)


@router.post("/grants/{access_id}/rotate")
def grant_rotate(access_id: str, request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    settings = _settings(request)
    store = _store(request)
    try:
        rotated = store.rotate_access(access_id)
    except KeyError as exc:
        return _redirect("/ui/grants?error=" + quote(str(exc)))
    claim_url = f"{settings.public_base_url}/simplefin/claim/{rotated['token']}"
    body = _grant_token_block(rotated["token"], claim_url, rotated["access_id"])
    body += '<p><a href="/ui/grants">Back to grants</a></p>'
    return _page(request, "Grant rotated", body)


@router.post("/grants/{access_id}/revoke")
def grant_revoke(access_id: str, request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    ok = _store(request).revoke_access(access_id)
    return _redirect("/ui/grants?notice=" + quote("Grant revoked" if ok else "Grant not found"))


# --------------------------------------------------------------- connections
@router.get("/connections", response_class=HTMLResponse)
def connections_page(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    settings = _settings(request)
    connections = store.list_connections()
    rows = []
    for conn in connections:
        hint = ""
        if conn["status"] != "good":
            if conn["provider"] == "plaid":
                hint = '<a href="/ui/plaid">Reconnect with Plaid</a>'
            elif conn["provider"] == "mx":
                hint = '<a href="/ui/mx">Reconnect with MX</a>'
            elif conn["provider"] == "simplefin":
                hint = '<a href="/ui/sources">Update SimpleFIN source</a>'
            else:
                hint = "Re-import or reconnect this source"
        rows.append(
            f"<tr><td><strong>{escape(conn['name'])}</strong></td><td>{escape(conn['provider'])}</td>"
            f"<td>{_status_badge(conn['status'])}</td><td>{escape(_ts(conn.get('last_sync_at')))}</td><td>{hint}</td></tr>"
        )
    table = "".join(rows) or '<tr><td colspan="5"><div class="empty">No connections yet. <a href="/ui/add">Add an account source</a>.</div></td></tr>'
    plaid_ready = bool(settings.plaid_client_id and settings.plaid_secret)
    mx_ready = bool(settings.mx_client_id and settings.mx_api_key)
    sync_buttons = ""
    if store.list_plaid_items():
        sync_buttons += '<form class="inline" method="post" action="/ui/sync/plaid"><button type="submit" class="secondary">Sync Plaid now</button></form>'
    if store.get_setting("mx_user_guid"):
        sync_buttons += '<form class="inline" method="post" action="/ui/sync/mx"><button type="submit" class="secondary">Sync MX now</button></form>'
    if store.list_simplefin_sources():
        sync_buttons += '<form class="inline" method="post" action="/ui/sync/simplefin"><button type="submit" class="secondary">Sync SimpleFIN now</button></form>'
    sources = store.list_simplefin_sources()
    source_rows = "".join(
        f"<tr><td>{s['id']}</td><td><strong>{escape(s['label'] or '')}</strong></td>"
        f"<td>{escape(s['access_url'].split('@')[-1])}</td>"
        f'<td><a class="btn ghost small" href="/ui/sources?edit={s["id"]}">Update URL</a></td></tr>'
        for s in sources
    ) or '<tr><td colspan="4"><div class="empty">No SimpleFIN sources</div></td></tr>'
    toolbar = f'<div class="toolbar">{sync_buttons}</div>' if sync_buttons else ""
    actions = '<a class="btn primary" href="/ui/add">Add accounts</a>'
    body = f"""
{toolbar}
<div class="card option-card">
  <div class="option-icon">{_icon("connections")}</div>
  <h2>Account sources</h2>
  <p>Plaid: <a href="/ui/plaid">Plaid connection</a> ({'configured' if plaid_ready else 'not configured'})</p>
  <p>MX: <a href="/ui/mx">MX connection</a> ({'configured' if mx_ready else 'not configured'})</p>
  <p>SimpleFIN chaining: <a href="/ui/sources">SimpleFIN sources</a></p>
</div>
<h2>Connections</h2>
<table><thead><tr><th>Institution</th><th>Provider</th><th>Status</th><th>Last sync</th><th>Reconnect</th></tr></thead><tbody>{table}</tbody></table>
<h2>SimpleFIN sources</h2>
<table><thead><tr><th>ID</th><th>Label</th><th>Host</th><th></th></tr></thead><tbody>{source_rows}</tbody></table>
"""
    return _page(request, "Connections", body, actions=actions)


@router.post("/sync/{provider}")
def sync_provider_ui(provider: str, request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    if provider not in ("plaid", "mx", "simplefin"):
        return _redirect("/ui/connections?error=" + quote("Only plaid, mx and simplefin can be synced from the UI"))
    try:
        result = sync_and_record(_store(request), provider)
    except Exception as exc:  # noqa: BLE001 - shown to the operator
        return _redirect("/ui/connections?error=" + quote(str(exc)))
    return _redirect(
        "/ui/connections?notice="
        + quote(f"Synced {provider}: {result['status']} {json.dumps(result['synced'])}")
    )


# ---------------------------------------------------------------------- plaid
@router.get("/plaid", response_class=HTMLResponse)
def plaid_page(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    settings = _settings(request)
    items = store.list_plaid_items()
    reconnect_id = request.query_params.get("reconnect") or ""
    rows = "".join(
        f"<tr><td><code>{escape(i['item_id'])}</code></td><td><strong>{escape(i['institution_name'] or '')}</strong></td>"
        f"<td>{_status_badge(i['status'])}</td><td>{escape(i['error_code'] or '')}</td>"
        f'<td><div class="row-actions"><a class="btn ghost small" href="/ui/plaid?reconnect={escape(i["item_id"])}">Reconnect</a>'
        f'<form class="inline" method="post" action="/ui/plaid/remove/{escape(i["item_id"])}">'
        f'<button type="submit" class="danger small">Remove</button></form></div></td></tr>'
        for i in items
    ) or '<tr><td colspan="5"><div class="empty">No Plaid items yet</div></td></tr>'
    configured = bool(settings.plaid_client_id and settings.plaid_secret)
    actions = '<a class="btn secondary" href="/ui/add">Back to Add accounts</a>'
    if not configured:
        body = f"""
<div class="card">
  <div class="toolbar">{_badge("Setup needed", "warn")}</div>
  <h2>Connect Plaid</h2>
  <p>Plaid is not configured. Set <code>PLAID_CLIENT_ID</code>, <code>PLAID_SECRET</code> and
  <code>PLAID_ENV</code> (sandbox/development/production) in the server environment and restart.</p>
</div>
<h2>Plaid items</h2><table><thead><tr><th>Item</th><th>Institution</th><th>Status</th><th>Error</th><th></th></tr></thead><tbody>{rows}</tbody></table>
"""
        return _page(request, "Plaid", body, actions=actions)
    mode_attr = f' data-item="{escape(reconnect_id)}"' if reconnect_id else ""
    script = f"""
<script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>
<div class="card">
  <div class="toolbar">{_badge("Configured", "good")}</div>
  <h2>Connect a bank</h2>
  <p>Use Plaid Link to connect a US or Canadian institution. After linking, sync Plaid to pull balances and transactions.</p>
  <button id="plaid-link" class="primary" type="button"{mode_attr}>{"Reconnect item" if reconnect_id else "Connect a bank with Plaid"}</button>
</div>
<script>
document.getElementById('plaid-link').onclick = async () => {{
  const item = document.getElementById('plaid-link').dataset.item || '';
  const q = item ? '?item_id=' + encodeURIComponent(item) : '';
  const resp = await fetch('/ui/plaid/link-token' + q);
  const data = await resp.json();
  if (!resp.ok) {{ alert(data.detail || 'Could not create a link token'); return; }}
  const handler = Plaid.create({{
    token: data.link_token,
    onSuccess: async (public_token, metadata) => {{
      if (item) {{ location.href = '/ui/plaid?notice=Reconnected'; return; }}
      await fetch('/ui/plaid/exchange', {{method: 'POST', headers: {{'Content-Type': 'application/x-www-form-urlencoded'}},
        body: new URLSearchParams({{public_token: public_token, institution_name: (metadata.institution && metadata.institution.name) || ''}})}});
      location.href = '/ui/plaid?notice=Connected';
    }},
  }});
  handler.open();
}};
</script>
"""
    body = f"""
<div class="toolbar">
  <span class="muted">Plaid environment: <code>{escape(settings.plaid_env)}</code></span>
  <form id="sync-form" method="post" action="/ui/sync/plaid"><button type="submit" class="secondary">Sync Plaid now</button></form>
</div>
<h2>Plaid items</h2><table><thead><tr><th>Item</th><th>Institution</th><th>Status</th><th>Error</th><th></th></tr></thead><tbody>{rows}</tbody></table>
<details class="card"><summary>Headless exchange</summary>
<form method="post" action="/ui/plaid/exchange">
<label>Public token</label><input type="text" name="public_token">
<label>Institution name (optional)</label><input type="text" name="institution_name">
<button type="submit">Exchange</button></form></details>
"""
    return _page(request, "Plaid", body, script, actions=actions)


def _plaid_provider(request: Request) -> PlaidProvider:
    settings = _settings(request)
    return PlaidProvider(
        client_id=settings.plaid_client_id,
        secret=settings.plaid_secret,
        env=settings.plaid_env,
    )


@router.get("/plaid/link-token")
def plaid_link_token(request: Request) -> Response:
    if not _session_ok(request):
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    provider = _plaid_provider(request)
    if not provider.configured:
        return JSONResponse({"detail": "Plaid is not configured"}, status_code=400)
    item_id = request.query_params.get("item_id")
    try:
        if item_id:
            token = provider.update_link_token(_store(request), item_id)
        else:
            token = provider.client.create_link_token()
    except (PlaidError, ProviderError, KeyError) as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    return JSONResponse({"link_token": token})


@router.post("/plaid/exchange")
async def plaid_exchange(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    form = await _form(request)
    public_token = _one(form, "public_token")
    institution_name = _one(form, "institution_name") or None
    if not public_token:
        return _redirect("/ui/plaid?error=" + quote("public_token is required"))
    try:
        created = _plaid_provider(request).exchange_and_store(_store(request), public_token, institution_name=institution_name)
    except ProviderError as exc:
        return _redirect("/ui/plaid?error=" + quote(str(exc)))
    return _redirect("/ui/plaid?notice=" + quote(f"Connected item {created['item_id']}; run Sync Plaid now"))


@router.post("/plaid/remove/{item_id}")
def plaid_remove(item_id: str, request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    ok = _plaid_provider(request).remove_item(_store(request), item_id)
    return _redirect("/ui/plaid?notice=" + quote("Plaid item removed" if ok else "Plaid item not found"))


# ------------------------------------------------------------------------- mx
def _mx_provider(request: Request) -> MxProvider:
    settings = _settings(request)
    return MxProvider(
        client_id=settings.mx_client_id,
        api_key=settings.mx_api_key,
        env=settings.mx_env,
        api_version=settings.mx_api_version,
        user_id=settings.mx_user_id,
    )


@router.get("/mx", response_class=HTMLResponse)
def mx_page(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    settings = _settings(request)
    connections = [conn for conn in store.list_connections() if conn["provider"] == "mx"]
    rows = "".join(
        f"<tr><td><strong>{escape(conn['name'])}</strong></td><td>{_status_badge(conn['status'])}</td>"
        f"<td>{escape(_ts(conn.get('last_sync_at')))}</td></tr>"
        for conn in connections
    ) or '<tr><td colspan="3"><div class="empty">No MX connections yet</div></td></tr>'
    table = (
        "<h2>MX connections</h2><table><thead><tr><th>Institution</th><th>Status</th><th>Last sync</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )
    configured = bool(settings.mx_client_id and settings.mx_api_key)
    actions = '<a class="btn secondary" href="/ui/add">Back to Add accounts</a>'
    if not configured:
        body = f"""
<div class="card">
  <div class="toolbar">{_badge("Setup needed", "warn")}</div>
  <h2>Connect MX</h2>
  <p>MX is not configured. Set <code>MX_CLIENT_ID</code>, <code>MX_API_KEY</code> and
  <code>MX_ENV</code> (development or production) in the server environment and restart.
  Add the server's outbound IP to the MX Client Dashboard allowlist first.</p>
</div>
{table}
"""
        return _page(request, "MX", body, actions=actions)
    body = f"""
<div class="toolbar">
  <span class="muted">MX environment: <code>{escape(settings.mx_env)}</code></span>
  <form method="post" action="/ui/sync/mx"><button type="submit" class="secondary">Sync MX now</button></form>
</div>
<div class="card">
  <div class="toolbar">{_badge("Configured", "good")}</div>
  <h2>Connect a bank with MX</h2>
  <p>Open MX Connect in a new tab, link the institution, then return here and run Sync MX now.
  MX handles bank credentials; OpenBankSync stores only the MX user and aggregated data.</p>
  <a class="btn primary" href="/ui/mx/connect" target="_blank" rel="noopener">Connect a bank with MX</a>
</div>
{table}
"""
    return _page(request, "MX", body, actions=actions)


@router.get("/mx/connect")
def mx_connect(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    try:
        url = _mx_provider(request).widget_url(_store(request))
    except (MxError, ProviderError) as exc:
        return _redirect("/ui/mx?error=" + quote(str(exc)))
    return RedirectResponse(url, status_code=303)


# ------------------------------------------------------------------ sources
@router.get("/sources", response_class=HTMLResponse)
def sources_page(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    edit_id = request.query_params.get("edit") or ""
    sources = store.list_simplefin_sources()
    rows = "".join(
        f"<tr><td>{s['id']}</td><td><strong>{escape(s['label'] or '')}</strong></td>"
        f"<td>{escape(s['access_url'].split('@')[-1])}</td>"
        f'<td><div class="row-actions"><a class="btn ghost small" href="/ui/sources?edit={s["id"]}">Update</a>'
        f'<form class="inline" method="post" action="/ui/sources/{s["id"]}/delete"><button type="submit" class="danger small">Delete</button></form></div></td></tr>'
        for s in sources
    ) or '<tr><td colspan="4"><div class="empty">No sources yet</div></td></tr>'
    edit_source = next((s for s in sources if str(s["id"]) == edit_id), None)
    if edit_source:
        edit_block = f"""
<div class="card"><h2>Update source {edit_source['id']} (reconnect)</h2>
<p class="muted">Paste a fresh SimpleFIN Access URL from the upstream provider after re-authenticating.</p>
<form method="post" action="/ui/sources/{edit_source['id']}/update">
<label for="source-url">Access URL</label><input id="source-url" type="password" name="access_url" value="{escape(edit_source['access_url'])}" autocomplete="off">
<label for="source-label">Label</label><input id="source-label" type="text" name="label" value="{escape(edit_source['label'] or '')}">
<button type="submit">Update</button></form></div>
"""
    else:
        edit_block = ""
    actions = '<a class="btn secondary" href="/ui/add">Back to Add accounts</a>'
    body = f"""
<p class="lede">Add another SimpleFIN server (SimpleFIN Bridge, BankSync, or another OpenBankSync) to chain its accounts into this bridge.</p>
<div class="card"><h2>Add SimpleFIN source</h2>
<form method="post" action="/ui/sources/add">
<label for="new-source-label">Label</label><input id="new-source-label" type="text" name="label" placeholder="BankSync">
<label for="new-source-url">Access URL</label><input id="new-source-url" type="text" name="access_url" placeholder="https://id:secret@host/simplefin" autocomplete="off">
<button type="submit">Add source</button></form></div>
{edit_block}
<h2>Sources</h2><table><thead><tr><th>ID</th><th>Label</th><th>Host</th><th></th></tr></thead><tbody>{rows}</tbody></table>
"""
    return _page(request, "SimpleFIN sources", body, actions=actions)


@router.post("/sources/add")
async def source_add(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    form = await _form(request)
    access_url = _one(form, "access_url")
    if not access_url:
        return _redirect("/ui/sources?error=" + quote("Access URL is required"))
    _store(request).add_simplefin_source(_one(form, "label") or None, access_url)
    return _redirect("/ui/sources?notice=" + quote("Source added; click Sync SimpleFIN now"))


@router.post("/sources/{source_id}/update")
async def source_update(source_id: int, request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    form = await _form(request)
    ok = _store(request).update_simplefin_source(source_id, _one(form, "access_url"), _one(form, "label") or None)
    return _redirect("/ui/sources?notice=" + quote("Source updated" if ok else "Source not found"))


@router.post("/sources/{source_id}/delete")
def source_delete(source_id: int, request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    ok = _store(request).remove_simplefin_source(source_id)
    return _redirect("/ui/sources?notice=" + quote("Source deleted" if ok else "Source not found"))


# -------------------------------------------------------------- transactions
@router.get("/transactions", response_class=HTMLResponse)
def transactions_page(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    accounts = store.list_accounts()
    names = {a["id"]: a["name"] for a in accounts}
    account_id = request.query_params.get("account") or None
    account_ids = [account_id] if account_id else [a["id"] for a in accounts]
    rows = store.list_transactions(
        account_ids,
        include_pending=bool(request.query_params.get("pending")),
        category=request.query_params.get("category") or None,
        search=request.query_params.get("q") or None,
        limit=300,
        include_excluded=bool(request.query_params.get("excluded")),
    )
    table_rows = "".join(
        f"<tr><td>{escape(_ts(t.get('transacted_at') or t.get('posted')))}</td>"
        f"<td>{escape(names.get(t['account_id'], t['account_id']))}</td><td>{escape(str(t['amount']))}</td>"
        f"<td>{escape(t.get('payee') or '')}</td><td>{escape(t.get('description') or '')}</td>"
        f"<td>{escape(t.get('category') or '')}</td><td>{escape(t.get('tags') or '')}</td>"
        f"<td>{'yes' if t['pending'] else ''}</td></tr>"
        for t in rows
    ) or '<tr><td colspan="8" class="muted">No transactions</td></tr>'
    options = "".join(
        f'<option value="{escape(a["id"])}"{" selected" if a["id"] == account_id else ""}>{escape(a["name"])}</option>'
        for a in accounts
    )
    body = f"""
<div class="card"><h2>Filters</h2>
<form method="get" action="/ui/transactions" class="form-grid">
<div><label for="tx-account">Account</label><select id="tx-account" name="account"><option value="">All accounts</option>{options}</select></div>
<div><label for="tx-search">Search</label><input id="tx-search" type="text" name="q" value="{escape(request.query_params.get('q') or '')}" placeholder="Payee or description"></div>
<div><label for="tx-category">Category</label><input id="tx-category" type="text" name="category" value="{escape(request.query_params.get('category') or '')}"></div>
<div class="full"><div class="check-grid">
<label><input type="checkbox" name="pending" value="1" {'checked' if request.query_params.get('pending') else ''}> Include pending</label>
<label><input type="checkbox" name="excluded" value="1" {'checked' if request.query_params.get('excluded') else ''}> Include excluded</label>
</div><button type="submit">Apply filters</button></div>
</form></div>
<table>
<thead><tr><th>Date</th><th>Account</th><th class="amount">Amount</th><th>Payee</th><th>Description</th><th>Category</th><th>Tags</th><th>Pending</th></tr></thead>
<tbody>{table_rows}</tbody></table>
"""
    return _page(request, "Transactions", body)


# --------------------------------------------------------------------- feeds
@router.get("/feeds", response_class=HTMLResponse)
def feeds_page(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    accounts = store.list_accounts()
    feeds = store.list_feeds()
    rows = []
    for feed in feeds:
        rows.append(
            f"<tr><td>{escape(feed['id'])}</td><td>{escape(feed['name'])}</td><td>{escape(feed['destination'])}</td>"
            f"<td>{escape(json.dumps(feed['config']))}</td><td>{escape(str(feed['schedule_minutes'] or 'manual'))}</td>"
            f"<td>{escape(_ts(feed['last_run_at']))}</td>"
            f'<td><div class="row-actions"><form class="inline" method="post" action="/ui/feeds/{escape(feed["id"])}/run">'
            f'<button type="submit" class="secondary small">Run</button></form>'
            f'<form class="inline" method="post" action="/ui/feeds/{escape(feed["id"])}/delete">'
            f'<button type="submit" class="danger small">Delete</button></form></div></td></tr>'
        )
    table = "".join(rows) or '<tr><td colspan="7"><div class="empty">No feeds yet</div></td></tr>'
    runs = store.list_feed_runs(limit=20)
    run_rows = "".join(
        f"<tr><td>{escape(_ts(r['started_at']))}</td><td>{escape(r['feed_id'])}</td><td>{_status_badge(r['status'])}</td>"
        f"<td>{r['rows']}</td><td>{escape(r['error'] or '')}</td></tr>"
        for r in runs
    ) or '<tr><td colspan="5"><div class="empty">No feed runs yet</div></td></tr>'
    checks = "".join(
        f'<label><input type="checkbox" name="account" value="{escape(a["id"])}"> {escape(a["name"])}</label>'
        for a in accounts
    )
    dest_options = "".join(f"<option>{d}</option>" for d in DESTINATIONS)
    body = f"""
<p class="muted">Feeds export transactions to a file (csv/jsonl) or webhook. Leave accounts unchecked to include all accounts.
Schedule is in minutes (empty = manual). Field map is optional JSON: {{"out_column": "source_field"}}.</p>
<div class="card"><h2>Create feed</h2><form method="post" action="/ui/feeds/create">
<label>Name</label><input type="text" name="name" required>
<label>Destination</label><select name="destination">{dest_options}</select>
<label>File path (csv/jsonl)</label><input type="text" name="path" placeholder="/data/export.csv">
<label>Webhook URL</label><input type="text" name="url" placeholder="https://example.com/hook">
<label>Webhook secret (optional)</label><input type="password" name="secret" autocomplete="off">
<label>Schedule minutes (optional)</label><input type="number" name="schedule_minutes" min="1">
<label>Field map JSON (optional)</label><textarea name="field_map"></textarea>
<div class="check-grid">{checks}</div>
<p><button type="submit">Create feed</button></p></form></div>
<h2>Feeds</h2><table><thead><tr><th>ID</th><th>Name</th><th>Destination</th><th>Config</th><th>Schedule</th><th>Last run</th><th></th></tr></thead><tbody>{table}</tbody></table>
<h2>Recent feed runs</h2><table><thead><tr><th>Started</th><th>Feed</th><th>Status</th><th>Rows</th><th>Error</th></tr></thead><tbody>{run_rows}</tbody></table>
"""
    return _page(request, "Feeds", body)


@router.post("/feeds/create")
async def feed_create(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    form = await _form(request)
    name = _one(form, "name")
    destination = _one(form, "destination")
    if not name or destination not in DESTINATIONS:
        return _redirect("/ui/feeds?error=" + quote("Name and a valid destination are required"))
    config: dict[str, Any] = {}
    if destination in ("csv", "jsonl"):
        config["path"] = _one(form, "path")
    elif destination == "webhook":
        config["url"] = _one(form, "url")
        secret = _one(form, "secret")
        if secret:
            config["secret"] = secret
    field_map = None
    raw_map = _one(form, "field_map")
    if raw_map:
        try:
            field_map = json.loads(raw_map)
            if not isinstance(field_map, dict):
                raise ValueError("field map must be a JSON object")
        except ValueError as exc:
            return _redirect("/ui/feeds?error=" + quote(f"Invalid field map: {exc}"))
    schedule_raw = _one(form, "schedule_minutes")
    try:
        schedule = int(schedule_raw) if schedule_raw else None
    except ValueError:
        schedule = None
    accounts = [a for a in form.get("account", []) if a] or None
    _store(request).create_feed(name, accounts, destination, config, field_map, schedule)
    return _redirect("/ui/feeds?notice=" + quote("Feed created"))


@router.post("/feeds/{feed_id}/run")
def feed_run(feed_id: str, request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    feed = store.get_feed(feed_id)
    if feed is None:
        return _redirect("/ui/feeds?error=" + quote("Feed not found"))
    result = run_feed(store, feed)
    if result["status"] != "ok":
        return _redirect("/ui/feeds?error=" + quote(str(result.get("error"))))
    return _redirect("/ui/feeds?notice=" + quote(f"Feed ran: {result['rows']} rows"))


@router.post("/feeds/{feed_id}/delete")
def feed_delete(feed_id: str, request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    ok = _store(request).delete_feed(feed_id)
    return _redirect("/ui/feeds?notice=" + quote("Feed deleted" if ok else "Feed not found"))


# --------------------------------------------------------------------- rules
@router.get("/rules", response_class=HTMLResponse)
def rules_page(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    rules = store.list_rules()
    rows = "".join(
        f"<tr><td>{r['id']}</td><td>{r['priority']}</td><td><strong>{escape(r['name'])}</strong></td>"
        f"<td><code>{escape(json.dumps(r['match']))}</code></td><td><code>{escape(json.dumps(r['actions']))}</code></td>"
        f"<td>{_badge('on' if r['enabled'] else 'off', 'good' if r['enabled'] else 'neutral')}</td>"
        f'<td><form class="inline" method="post" action="/ui/rules/{r["id"]}/delete"><button type="submit" class="danger small">Delete</button></form></td></tr>'
        for r in rules
    ) or '<tr><td colspan="7"><div class="empty">No rules yet</div></td></tr>'
    body = f"""
<p class="muted">Match keys: account_id, description_contains, description_regex, payee_contains, amount_min, amount_max, pending.
Action keys: set_payee, set_memo, set_category, add_tags (list), exclude (bool).</p>
<form class="inline" method="post" action="/ui/enrich"><button type="submit" class="secondary">Run enrichments now</button></form>
<div class="card"><h2>Create rule</h2><form method="post" action="/ui/rules/create">
<label>Name</label><input type="text" name="name" required>
<label>Priority (lower runs first)</label><input type="number" name="priority" value="100">
<label>Match (JSON)</label><textarea name="match">{{"description_contains": "COFFEE"}}</textarea>
<label>Actions (JSON)</label><textarea name="actions">{{"set_category": "Coffee", "add_tags": ["food"]}}</textarea>
<button type="submit">Create rule</button></form></div>
<h2>Rules</h2><table><thead><tr><th>ID</th><th>Priority</th><th>Name</th><th>Match</th><th>Actions</th><th>Enabled</th><th></th></tr></thead><tbody>{rows}</tbody></table>
"""
    return _page(request, "Rules", body)


@router.post("/rules/create")
async def rule_create(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    form = await _form(request)
    name = _one(form, "name")
    if not name:
        return _redirect("/ui/rules?error=" + quote("Rule name is required"))
    try:
        match = json.loads(_one(form, "match") or "{}")
        actions = json.loads(_one(form, "actions") or "{}")
        if not isinstance(match, dict) or not isinstance(actions, dict):
            raise ValueError("match and actions must be JSON objects")
    except ValueError as exc:
        return _redirect("/ui/rules?error=" + quote(f"Invalid rule JSON: {exc}"))
    try:
        priority = int(_one(form, "priority") or "100")
    except ValueError:
        priority = 100
    _store(request).create_rule(name, match, actions, priority)
    return _redirect("/ui/rules?notice=" + quote("Rule created; run enrichments to apply"))


@router.post("/rules/{rule_id}/delete")
def rule_delete(rule_id: int, request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    ok = _store(request).delete_rule(rule_id)
    return _redirect("/ui/rules?notice=" + quote("Rule deleted" if ok else "Rule not found"))


@router.post("/enrich")
def enrich_ui(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    counts = run_enrichments(_store(request))
    return _redirect("/ui/rules?notice=" + quote(f"Enrichments applied: {json.dumps(counts)}"))


# ------------------------------------------------------------------ webhooks
@router.get("/webhooks", response_class=HTMLResponse)
def webhooks_page(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    hooks = store.list_webhooks()
    rows = "".join(
        f"<tr><td>{escape(h['id'])}</td><td><strong>{escape(h['name'])}</strong></td><td>{escape(h['url'])}</td>"
        f"<td>{escape(', '.join(h['events']) or 'all events')}</td><td>{_badge('on' if h['enabled'] else 'off', 'good' if h['enabled'] else 'neutral')}</td>"
        f'<td><form class="inline" method="post" action="/ui/webhooks/{h["id"]}/delete"><button type="submit" class="danger small">Delete</button></form></td></tr>'
        for h in hooks
    ) or '<tr><td colspan="6"><div class="empty">No webhooks yet</div></td></tr>'
    deliveries = store.list_webhook_deliveries(limit=20)
    delivery_rows = "".join(
        f"<tr><td>{escape(_ts(d['attempted_at']))}</td><td>{escape(d['webhook_id'])}</td><td>{escape(d['event'])}</td>"
        f"<td>{escape(str(d['status_code']))}</td><td>{_badge('ok' if d['ok'] else 'failed', 'good' if d['ok'] else 'danger')}</td><td>{escape(d['error'] or '')}</td></tr>"
        for d in deliveries
    ) or '<tr><td colspan="6"><div class="empty">No deliveries yet</div></td></tr>'
    body = f"""
<p class="muted">Events: sync.completed, sync.failed, feed.completed. Leave events empty to receive every event.</p>
<div class="card"><h2>Add webhook</h2><form method="post" action="/ui/webhooks/create">
<label>Name</label><input type="text" name="name" required>
<label>URL</label><input type="text" name="url" required>
<label>Signing secret (optional)</label><input type="password" name="secret" autocomplete="off">
<label>Events (comma separated)</label><input type="text" name="events" placeholder="sync.completed, feed.completed">
<button type="submit">Add webhook</button></form></div>
<h2>Webhooks</h2>
<table><thead><tr><th>ID</th><th>Name</th><th>URL</th><th>Events</th><th>Enabled</th><th></th></tr></thead><tbody>{rows}</tbody></table>
<h2>Recent deliveries</h2>
<table><thead><tr><th>Attempted</th><th>Webhook</th><th>Event</th><th>Status</th><th>Result</th><th>Error</th></tr></thead><tbody>{delivery_rows}</tbody></table>
"""
    return _page(request, "Webhooks", body)


@router.post("/webhooks/create")
async def webhook_create(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    form = await _form(request)
    name = _one(form, "name")
    url = _one(form, "url")
    if not name or not url:
        return _redirect("/ui/webhooks?error=" + quote("Name and URL are required"))
    events = [e.strip() for e in _one(form, "events").split(",") if e.strip()]
    _store(request).create_webhook(name, url, _one(form, "secret") or None, events)
    return _redirect("/ui/webhooks?notice=" + quote("Webhook added"))


@router.post("/webhooks/{webhook_id}/delete")
def webhook_delete(webhook_id: str, request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    ok = _store(request).delete_webhook(webhook_id)
    return _redirect("/ui/webhooks?notice=" + quote("Webhook deleted" if ok else "Webhook not found"))


# --------------------------------------------------------------------- keys
@router.get("/keys", response_class=HTMLResponse)
def keys_page(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    keys = _store(request).list_api_keys()
    rows_list: list[str] = []
    for key in keys:
        if key["revoked_at"]:
            action = ""
        else:
            kid = escape(key["id"])
            action = f'<form class="inline" method="post" action="/ui/keys/{kid}/revoke"><button type="submit" class="danger small">Revoke</button></form>'
        rows_list.append(
            f"<tr><td>{escape(key['id'])}</td><td>{escape(key['label'] or '')}</td>"
            f"<td>{escape(', '.join(key['scopes']))}</td><td>{escape(_ts(key['created_at']))}</td>"
            f"<td>{escape(_ts(key['last_used_at']))}</td><td>{'revoked' if key['revoked_at'] else 'active'}</td>"
            f"<td>{action}</td></tr>"
        )
    rows = "".join(rows_list) or '<tr><td colspan="7" class="muted">No API keys yet</td></tr>'
    scope_checks = "".join(
        f'<label><input type="checkbox" name="scope" value="{s}" checked> {s}</label>' for s in ALL_SCOPES
    )
    body = f"""
<p class="muted">Remote MCP clients authenticate to <code>POST /mcp</code> with
<code>Authorization: Bearer &lt;key&gt;</code> or <code>X-API-Key: &lt;key&gt;</code>.
Scopes: read, sync, tokens, feeds, admin (admin also implies all other scopes).</p>
<div class="card"><h3>Create API key</h3><form method="post" action="/ui/keys/create">
<label>Label</label><input type="text" name="label"><br>{scope_checks}
<p><button type="submit">Create key</button></p></form></div>
<h2>API keys</h2><table><tr><th>ID</th><th>Label</th><th>Scopes</th><th>Created</th><th>Last used</th><th>Status</th><th></th></tr>{rows}</table>
"""
    return _page(request, "API keys", body)


@router.post("/keys/create")
async def key_create(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    form = await _form(request)
    scopes = [s for s in form.get("scope", []) if s in ALL_SCOPES]
    created = _store(request).create_api_key(_one(form, "label") or None, scopes or ["read"])
    body = (
        f'<div class="card"><h3>API key created: {escape(created["id"])}</h3>'
        f"<p class='muted'>Copy this key now. It is not shown again.</p>"
        f'<label>API key</label><pre>{escape(created["key"])}</pre>'
        f'<label>Scopes</label><pre>{escape(", ".join(created["scopes"]))}</pre></div>'
        '<p><a href="/ui/keys">Back to API keys</a></p>'
    )
    return _page(request, "API key created", body)


@router.post("/keys/{key_id}/revoke")
def key_revoke(key_id: str, request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    ok = _store(request).revoke_api_key(key_id)
    return _redirect("/ui/keys?notice=" + quote("Key revoked" if ok else "Key not found"))


# -------------------------------------------------------------- sync history
@router.get("/sync", response_class=HTMLResponse)
def sync_history(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    runs = _store(request).list_sync_runs(limit=100)
    rows = "".join(
        f"<tr><td>{r['id']}</td><td>{escape(_ts(r['started_at']))}</td><td>{escape(_ts(r['finished_at']))}</td>"
        f"<td>{escape(r['provider'])}</td><td>{_status_badge(r['status'])}</td>"
        f"<td><code>{escape(json.dumps(r['counts']) if r['counts'] else '')}</code></td><td>{escape(r['error'] or '')}</td></tr>"
        for r in runs
    ) or '<tr><td colspan="7"><div class="empty">No sync runs yet</div></td></tr>'
    body = f"""
<h2>Sync history</h2>
<table><thead><tr><th>ID</th><th>Started</th><th>Finished</th><th>Provider</th><th>Status</th><th>Counts</th><th>Error</th></tr></thead>
<tbody>{rows}</tbody></table>
"""
    return _page(request, "Sync history", body)
