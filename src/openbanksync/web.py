"""Server-rendered admin UI: grants, connections, feeds, enrichments, webhooks, API keys."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from html import escape
from typing import Any
from urllib.parse import parse_qs, quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .auth import check_password, make_session, verify_session
from .config import Settings
from .enrich import run_enrichments
from .feeds import DESTINATIONS, run_feed
from .providers import PlaidError, PlaidProvider, ProviderError
from .store import ALL_SCOPES, Store, make_setup_token
from .sync import sync_and_record

router = APIRouter(prefix="/ui", tags=["ui"])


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
    text = request.query_params.get("notice") or request.query_params.get("error") or ""
    if not text:
        return ""
    return f'<p class="notice">{escape(text)}</p>'


def _nav(request: Request) -> str:
    if not _session_ok(request):
        return ""
    links = [
        ("/ui", "Dashboard"),
        ("/ui/grants", "Grants"),
        ("/ui/connections", "Connections"),
        ("/ui/transactions", "Transactions"),
        ("/ui/feeds", "Feeds"),
        ("/ui/rules", "Rules"),
        ("/ui/webhooks", "Webhooks"),
        ("/ui/keys", "API keys"),
        ("/ui/sync", "Sync history"),
    ]
    items = " ".join(f'<a href="{href}">{label}</a>' for href, label in links)
    logout = ""
    if _settings(request).ui_locked:
        logout = ' <form method="post" action="/ui/logout" style="display:inline"><button>Logout</button></form>'
    return f'<nav>{items}{logout}</nav><hr>'


def _page(request: Request, title: str, body: str, script: str = "") -> HTMLResponse:
    return HTMLResponse(
        f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} - OpenBankSync</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:1100px;margin:1.5rem auto;padding:0 1rem;color:#1a1a1a}}
nav a{{margin-right:.8rem}} table{{border-collapse:collapse;width:100%;margin:.8rem 0}}
td,th{{border:1px solid #ddd;padding:.35rem .5rem;text-align:left;vertical-align:top;font-size:.92rem}}
code{{background:#f4f4f4;padding:.1rem .3rem}} pre{{background:#f4f4f4;padding:.8rem;overflow:auto}}
form.inline{{display:inline}} .notice{{background:#eef6ff;border:1px solid #bdd7f5;padding:.5rem .8rem}}
.error{{background:#fff0f0;border-color:#f5bdbd}} label{{display:block;margin:.35rem 0 .2rem}}
input[type=text],input[type=password],input[type=number],select,textarea{{width:24rem;max-width:100%;padding:.25rem}}
textarea{{height:4.5rem}} .muted{{color:#666}} .card{{border:1px solid #ddd;border-radius:6px;padding:.8rem 1rem;margin:.8rem 0}}
button{{cursor:pointer}}
</style></head>
<body><h1>OpenBankSync</h1>{_nav(request)}{_notice(request)}{body}{script}</body></html>"""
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
        "Login",
        f'<div class="card"><h2>Admin login</h2><form method="post" action="/ui/login">'
        f'<input type="hidden" name="next" value="{nxt}">'
        f'<label>Password</label><input type="password" name="password" autofocus> '
        f'<button type="submit">Log in</button></form></div>',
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
@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    accounts = store.list_accounts()
    connections = store.list_connections()
    runs = store.list_sync_runs(limit=10)
    account_rows = "".join(
        f"<tr><td>{escape(a['name'])}</td><td>{escape(a['currency'])}</td><td>{escape(str(a['balance']))}</td>"
        f"<td>{escape(a['connection_id'])}</td></tr>"
        for a in accounts
    ) or '<tr><td colspan="4" class="muted">No accounts yet. Connect Plaid, add a SimpleFIN source, or import a snapshot.</td></tr>'
    conn_rows = "".join(
        f"<tr><td>{escape(c['name'])}</td><td>{escape(c['provider'])}</td>"
        f"<td>{escape(c['status'])}</td><td>{escape(_ts(c.get('last_sync_at')))}</td></tr>"
        for c in connections
    ) or '<tr><td colspan="4" class="muted">No connections</td></tr>'
    run_rows = "".join(
        f"<tr><td>{escape(_ts(r['started_at']))}</td><td>{escape(r['provider'])}</td><td>{escape(r['status'])}</td>"
        f"<td>{escape(json.dumps(r['counts']) if r['counts'] else '')}</td><td>{escape(r['error'] or '')}</td></tr>"
        for r in runs
    ) or '<tr><td colspan="5" class="muted">No sync runs yet</td></tr>'
    body = f"""
<div class="card"><strong>{len(accounts)}</strong> accounts, <strong>{len(connections)}</strong> connections,
<strong>{len(store.list_accesses())}</strong> grants, <strong>{len(store.list_feeds())}</strong> feeds.</div>
<h2>Connections</h2><table><tr><th>Institution</th><th>Provider</th><th>Status</th><th>Last sync</th></tr>{conn_rows}</table>
<h2>Accounts</h2><table><tr><th>Name</th><th>Currency</th><th>Balance</th><th>Connection</th></tr>{account_rows}</table>
<h2>Recent sync runs</h2><table><tr><th>Started</th><th>Provider</th><th>Status</th><th>Counts</th><th>Error</th></tr>{run_rows}</table>
"""
    return _page(request, "Dashboard", body)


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
                f'<form class="inline" method="post" action="/ui/grants/{escape(access["id"])}/rotate">'
                f'<button type="submit">Rotate</button></form> '
                f'<form class="inline" method="post" action="/ui/grants/{escape(access["id"])}/revoke">'
                f'<button type="submit">Revoke</button></form>'
            )
        rows.append(
            f"<tr><td>{escape(access['id'])}</td><td>{escape(access['label'] or '')}</td>"
            f"<td>{escape(scope)}</td><td>{escape(status)}</td><td>{escape(_ts(access['created_at']))}</td><td>{actions}</td></tr>"
        )
    table = "".join(rows) or '<tr><td colspan="6" class="muted">No grants yet</td></tr>'
    checks = "".join(
        f'<label><input type="checkbox" name="account" value="{escape(a["id"])}"> {escape(a["name"])} '
        f"({escape(a['currency'])} {escape(str(a['balance']))})</label>"
        for a in accounts
    ) or '<p class="muted">No accounts to scope by yet.</p>'
    body = f"""
<h2>Create a grant</h2>
<div class="card"><form method="post" action="/ui/grants/create">
<label>Label</label><input type="text" name="label" placeholder="Sure">
<p class="muted">Leave every account unchecked to grant access to all accounts (including future ones).</p>
{checks}
<p><button type="submit">Create setup token</button></p></form></div>
<h2>Grants</h2><table><tr><th>ID</th><th>Label</th><th>Scope</th><th>Status</th><th>Created</th><th>Actions</th></tr>{table}</table>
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
        if conn["status"] == "requires_reauth":
            if conn["provider"] == "plaid":
                hint = '<a href="/ui/plaid">Reconnect with Plaid</a>'
            elif conn["provider"] == "simplefin":
                hint = '<a href="/ui/sources">Update SimpleFIN source</a>'
            else:
                hint = "Re-import or reconnect this source"
        rows.append(
            f"<tr><td>{escape(conn['name'])}</td><td>{escape(conn['provider'])}</td>"
            f"<td>{escape(conn['status'])}</td><td>{escape(_ts(conn.get('last_sync_at')))}</td><td>{hint}</td></tr>"
        )
    table = "".join(rows) or '<tr><td colspan="5" class="muted">No connections yet</td></tr>'
    plaid_ready = bool(settings.plaid_client_id and settings.plaid_secret)
    sync_buttons = ""
    if store.list_plaid_items():
        sync_buttons += '<form class="inline" method="post" action="/ui/sync/plaid"><button>Sync Plaid now</button></form> '
    if store.list_simplefin_sources():
        sync_buttons += '<form class="inline" method="post" action="/ui/sync/simplefin"><button>Sync SimpleFIN now</button></form> '
    sources = store.list_simplefin_sources()
    source_rows = "".join(
        f"<tr><td>{s['id']}</td><td>{escape(s['label'] or '')}</td>"
        f"<td>{escape(s['access_url'].split('@')[-1])}</td>"
        f'<td><a href="/ui/sources?edit={s["id"]}">Update URL</a></td></tr>'
        for s in sources
    ) or '<tr><td colspan="4" class="muted">No SimpleFIN sources</td></tr>'
    body = f"""
<p>{sync_buttons}</p>
<p><a href="/ui/plaid">Plaid connection</a> ({'configured' if plaid_ready else 'not configured'}) -
<a href="/ui/sources">SimpleFIN sources</a></p>
<h2>Connections</h2>
<table><tr><th>Institution</th><th>Provider</th><th>Status</th><th>Last sync</th><th>Reconnect</th></tr>{table}</table>
<h2>SimpleFIN sources</h2>
<table><tr><th>ID</th><th>Label</th><th>Host</th><th></th></tr>{source_rows}</table>
"""
    return _page(request, "Connections", body)


@router.post("/sync/{provider}")
def sync_provider_ui(provider: str, request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    if provider not in ("plaid", "simplefin"):
        return _redirect("/ui/connections?error=" + quote("Only plaid and simplefin can be synced from the UI"))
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
        f"<tr><td>{escape(i['item_id'])}</td><td>{escape(i['institution_name'] or '')}</td>"
        f"<td>{escape(i['status'])}</td><td>{escape(i['error_code'] or '')}</td>"
        f'<td><a href="/ui/plaid?reconnect={escape(i["item_id"])}">Reconnect</a> '
        f'<form class="inline" method="post" action="/ui/plaid/remove/{escape(i["item_id"])}">'
        f'<button type="submit">Remove</button></form></td></tr>'
        for i in items
    ) or '<tr><td colspan="5" class="muted">No Plaid items yet</td></tr>'
    configured = bool(settings.plaid_client_id and settings.plaid_secret)
    if not configured:
        body = f"""
<div class="card"><p>Plaid is not configured. Set <code>PLAID_CLIENT_ID</code>, <code>PLAID_SECRET</code> and
<code>PLAID_ENV</code> (sandbox/development/production) in the server environment and restart.</p></div>
<h2>Plaid items</h2><table><tr><th>Item</th><th>Institution</th><th>Status</th><th>Error</th><th></th></tr>{rows}</table>
"""
        return _page(request, "Plaid", body)
    mode_attr = f' data-item="{escape(reconnect_id)}"' if reconnect_id else ""
    script = f"""
<script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>
<div class="card"><button id="plaid-link" type="button"{mode_attr}>{"Reconnect item" if reconnect_id else "Connect a bank with Plaid"}</button></div>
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
<p>Plaid environment: <code>{escape(settings.plaid_env)}</code>. After connecting, run
<button form="sync-form" type="submit">Sync Plaid now</button> on the connections page.</p>
<form id="sync-form" method="post" action="/ui/sync/plaid"></form>
<h2>Plaid items</h2><table><tr><th>Item</th><th>Institution</th><th>Status</th><th>Error</th><th></th></tr>{rows}</table>
<div class="card"><h3>Headless exchange</h3>
<form method="post" action="/ui/plaid/exchange">
<label>Public token</label><input type="text" name="public_token">
<label>Institution name (optional)</label><input type="text" name="institution_name">
<button type="submit">Exchange</button></form></div>
"""
    return _page(request, "Plaid", body, script)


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


# ------------------------------------------------------------------ sources
@router.get("/sources", response_class=HTMLResponse)
def sources_page(request: Request) -> Response:
    if not _session_ok(request):
        return _login_redirect(request)
    store = _store(request)
    edit_id = request.query_params.get("edit") or ""
    sources = store.list_simplefin_sources()
    rows = "".join(
        f"<tr><td>{s['id']}</td><td>{escape(s['label'] or '')}</td>"
        f"<td>{escape(s['access_url'].split('@')[-1])}</td>"
        f'<td><form class="inline" method="post" action="/ui/sources/{s["id"]}/delete"><button>Delete</button></form></td></tr>'
        for s in sources
    ) or '<tr><td colspan="4" class="muted">No sources yet</td></tr>'
    edit_source = next((s for s in sources if str(s["id"]) == edit_id), None)
    if edit_source:
        edit_block = f"""
<div class="card"><h3>Update source {edit_source['id']} (reconnect)</h3>
<p class="muted">Paste a fresh SimpleFIN Access URL from the upstream provider after re-authenticating.</p>
<form method="post" action="/ui/sources/{edit_source['id']}/update">
<label>Access URL</label><input type="text" name="access_url" value="{escape(edit_source['access_url'])}">
<label>Label</label><input type="text" name="label" value="{escape(edit_source['label'] or '')}">
<button type="submit">Update</button></form></div>
"""
    else:
        edit_block = ""
    body = f"""
<p>Add another SimpleFIN server (SimpleFIN Bridge, BankSync, or another OpenBankSync) to chain its accounts into this bridge.</p>
<div class="card"><h3>Add SimpleFIN source</h3>
<form method="post" action="/ui/sources/add">
<label>Label</label><input type="text" name="label" placeholder="BankSync">
<label>Access URL</label><input type="text" name="access_url" placeholder="https://id:secret@host/simplefin">
<button type="submit">Add source</button></form></div>
{edit_block}
<h2>Sources</h2><table><tr><th>ID</th><th>Label</th><th>Host</th><th></th></tr>{rows}</table>
"""
    return _page(request, "SimpleFIN sources", body)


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
<form method="get" action="/ui/transactions">
<label>Account</label><select name="account"><option value="">All accounts</option>{options}</select>
<label>Search</label><input type="text" name="q" value="{escape(request.query_params.get('q') or '')}">
<label>Category</label><input type="text" name="category" value="{escape(request.query_params.get('category') or '')}">
<label><input type="checkbox" name="pending" value="1" {'checked' if request.query_params.get('pending') else ''}> include pending</label>
<label><input type="checkbox" name="excluded" value="1" {'checked' if request.query_params.get('excluded') else ''}> include excluded</label>
<button type="submit">Filter</button></form>
<table><tr><th>Date</th><th>Account</th><th>Amount</th><th>Payee</th><th>Description</th><th>Category</th><th>Tags</th><th>Pending</th></tr>{table_rows}</table>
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
            f'<td><form class="inline" method="post" action="/ui/feeds/{escape(feed["id"])}/run">'
            f'<button>Run</button></form> '
            f'<form class="inline" method="post" action="/ui/feeds/{escape(feed["id"])}/delete">'
            f'<button>Delete</button></form></td></tr>'
        )
    table = "".join(rows) or '<tr><td colspan="7" class="muted">No feeds yet</td></tr>'
    runs = store.list_feed_runs(limit=20)
    run_rows = "".join(
        f"<tr><td>{escape(_ts(r['started_at']))}</td><td>{escape(r['feed_id'])}</td><td>{escape(r['status'])}</td>"
        f"<td>{r['rows']}</td><td>{escape(r['error'] or '')}</td></tr>"
        for r in runs
    ) or '<tr><td colspan="5" class="muted">No feed runs yet</td></tr>'
    checks = "".join(
        f'<label><input type="checkbox" name="account" value="{escape(a["id"])}"> {escape(a["name"])}</label>'
        for a in accounts
    )
    dest_options = "".join(f"<option>{d}</option>" for d in DESTINATIONS)
    body = f"""
<p class="muted">Feeds export transactions to a file (csv/jsonl) or webhook. Leave accounts unchecked to include all accounts.
Schedule is in minutes (empty = manual). Field map is optional JSON: {{"out_column": "source_field"}}.</p>
<div class="card"><h3>Create feed</h3><form method="post" action="/ui/feeds/create">
<label>Name</label><input type="text" name="name" required>
<label>Destination</label><select name="destination">{dest_options}</select>
<label>File path (csv/jsonl)</label><input type="text" name="path" placeholder="/data/export.csv">
<label>Webhook URL</label><input type="text" name="url" placeholder="https://example.com/hook">
<label>Webhook secret (optional)</label><input type="text" name="secret">
<label>Schedule minutes (optional)</label><input type="number" name="schedule_minutes" min="1">
<label>Field map JSON (optional)</label><textarea name="field_map"></textarea>
{checks}
<p><button type="submit">Create feed</button></p></form></div>
<h2>Feeds</h2><table><tr><th>ID</th><th>Name</th><th>Destination</th><th>Config</th><th>Schedule</th><th>Last run</th><th></th></tr>{table}</table>
<h2>Recent feed runs</h2><table><tr><th>Started</th><th>Feed</th><th>Status</th><th>Rows</th><th>Error</th></tr>{run_rows}</table>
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
        f"<tr><td>{r['id']}</td><td>{r['priority']}</td><td>{escape(r['name'])}</td>"
        f"<td><code>{escape(json.dumps(r['match']))}</code></td><td><code>{escape(json.dumps(r['actions']))}</code></td>"
        f"<td>{'on' if r['enabled'] else 'off'}</td>"
        f'<td><form class="inline" method="post" action="/ui/rules/{r["id"]}/delete"><button>Delete</button></form></td></tr>'
        for r in rules
    ) or '<tr><td colspan="7" class="muted">No rules yet</td></tr>'
    body = f"""
<p class="muted">Match keys: account_id, description_contains, description_regex, payee_contains, amount_min, amount_max, pending.
Action keys: set_payee, set_memo, set_category, add_tags (list), exclude (bool).</p>
<form class="inline" method="post" action="/ui/enrich"><button type="submit">Run enrichments now</button></form>
<div class="card"><h3>Create rule</h3><form method="post" action="/ui/rules/create">
<label>Name</label><input type="text" name="name" required>
<label>Priority (lower runs first)</label><input type="number" name="priority" value="100">
<label>Match (JSON)</label><textarea name="match">{{"description_contains": "COFFEE"}}</textarea>
<label>Actions (JSON)</label><textarea name="actions">{{"set_category": "Coffee", "add_tags": ["food"]}}</textarea>
<button type="submit">Create rule</button></form></div>
<h2>Rules</h2><table><tr><th>ID</th><th>Priority</th><th>Name</th><th>Match</th><th>Actions</th><th>Enabled</th><th></th></tr>{rows}</table>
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
        f"<tr><td>{escape(h['id'])}</td><td>{escape(h['name'])}</td><td>{escape(h['url'])}</td>"
        f"<td>{escape(', '.join(h['events']) or 'all events')}</td><td>{'on' if h['enabled'] else 'off'}</td>"
        f'<td><form class="inline" method="post" action="/ui/webhooks/{h["id"]}/delete"><button>Delete</button></form></td></tr>'
        for h in hooks
    ) or '<tr><td colspan="6" class="muted">No webhooks yet</td></tr>'
    deliveries = store.list_webhook_deliveries(limit=20)
    delivery_rows = "".join(
        f"<tr><td>{escape(_ts(d['attempted_at']))}</td><td>{escape(d['webhook_id'])}</td><td>{escape(d['event'])}</td>"
        f"<td>{escape(str(d['status_code']))}</td><td>{'ok' if d['ok'] else 'failed'}</td><td>{escape(d['error'] or '')}</td></tr>"
        for d in deliveries
    ) or '<tr><td colspan="6" class="muted">No deliveries yet</td></tr>'
    body = f"""
<p class="muted">Events: sync.completed, sync.failed, feed.completed. Leave events empty to receive every event.</p>
<div class="card"><h3>Add webhook</h3><form method="post" action="/ui/webhooks/create">
<label>Name</label><input type="text" name="name" required>
<label>URL</label><input type="text" name="url" required>
<label>Signing secret (optional)</label><input type="text" name="secret">
<label>Events (comma separated)</label><input type="text" name="events" placeholder="sync.completed, feed.completed">
<button type="submit">Add webhook</button></form></div>
<h2>Webhooks</h2><table><tr><th>ID</th><th>Name</th><th>URL</th><th>Events</th><th>Enabled</th><th></th></tr>{rows}</table>
<h2>Recent deliveries</h2><table><tr><th>Attempted</th><th>Webhook</th><th>Event</th><th>Status</th><th>Result</th><th>Error</th></tr>{delivery_rows}</table>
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
            action = f'<form class="inline" method="post" action="/ui/keys/{kid}/revoke"><button>Revoke</button></form>'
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
        f"<td>{escape(r['provider'])}</td><td>{escape(r['status'])}</td>"
        f"<td>{escape(json.dumps(r['counts']) if r['counts'] else '')}</td><td>{escape(r['error'] or '')}</td></tr>"
        for r in runs
    ) or '<tr><td colspan="7" class="muted">No sync runs yet</td></tr>'
    body = f"<h2>Sync history</h2><table><tr><th>ID</th><th>Started</th><th>Finished</th><th>Provider</th><th>Status</th><th>Counts</th><th>Error</th></tr>{rows}</table>"
    return _page(request, "Sync history", body)
