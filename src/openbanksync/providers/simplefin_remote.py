"""SimpleFIN provider: chain another SimpleFIN server (Bridge, BankSync, or self-hosted)."""

from __future__ import annotations

from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

from ..store import Store
from .base import Provider, ProviderError


def _split_access_url(access_url: str) -> tuple[str, tuple[str, str]]:
    """Return (base endpoint without credentials, (user, password))."""
    parts = urlsplit(access_url.strip())
    if not parts.scheme or not parts.hostname:
        raise ProviderError("simplefin source needs an http(s) Access URL")
    user = unquote(parts.username or "")
    password = unquote(parts.password or "")
    host = parts.hostname
    if parts.port:
        host = f"{host}:{parts.port}"
    base = f"{parts.scheme}://{host}{parts.path.rstrip('/')}"
    return base, (user, password)


class SimpleFinProvider(Provider):
    name = "simplefin"

    def __init__(self, transport: httpx.BaseTransport | None = None, timeout: float = 20.0):
        self.transport = transport
        self.timeout = timeout

    def fetch(self, store: Store | None = None) -> dict[str, Any]:
        if store is None:
            raise ProviderError("SimpleFIN provider reads its sources from the store; call sync(store)")
        payload: dict[str, Any] = {"connections": [], "accounts": [], "errors": [], "errlist": []}
        for source in store.list_simplefin_sources():
            data = self._fetch_source(source)
            payload["connections"].extend(data["connections"])
            payload["accounts"].extend(data["accounts"])
        return payload

    def _fetch_source(self, source: dict[str, Any]) -> dict[str, Any]:
        base, auth = _split_access_url(source["access_url"])
        try:
            with httpx.Client(timeout=self.timeout, transport=self.transport, auth=auth) as client:
                response = client.get(f"{base}/accounts", params={"version": "2", "pending": "1"})
        except httpx.HTTPError as exc:
            raise ProviderError(f"SimpleFIN source {source['id']} request failed: {exc}") from exc
        if response.status_code in (401, 403):
            raise ProviderError(
                f"SimpleFIN source {source['id']} authentication failed; update its Access URL"
            )
        if response.status_code >= 400:
            raise ProviderError(f"SimpleFIN source {source['id']} returned HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise ProviderError(f"SimpleFIN source {source['id']} did not return JSON") from exc
        return _prefix_snapshot(data, int(source["id"]), source.get("label"))

    def sync(self, store: Store) -> dict[str, Any]:
        sources = store.list_simplefin_sources()
        totals: dict[str, Any] = {"connections": 0, "accounts": 0, "transactions": 0, "errors": 0}
        failures: list[str] = []
        succeeded = 0
        for source in sources:
            try:
                data = self._fetch_source(source)
            except ProviderError as exc:
                totals["errors"] += 1
                failures.append(str(exc))
                prefix = f"sfin{source['id']}_"
                for conn in store.list_connections():
                    if conn["provider"] == "simplefin" and conn["id"].startswith(prefix):
                        store.mark_connection_status(conn["id"], "requires_reauth")
                continue
            counts = store.upsert_snapshot(data, provider=self.name)
            succeeded += 1
            totals["connections"] += counts["connections"]
            totals["accounts"] += counts["accounts"]
            totals["transactions"] += counts["transactions"]
        if sources and succeeded == 0 and failures:
            raise ProviderError("SimpleFIN sync failed for all sources: " + "; ".join(failures))
        return totals


def _prefix_snapshot(data: dict[str, Any], source_id: int, label: str | None) -> dict[str, Any]:
    prefix = f"sfin{source_id}_"

    def pid(value: Any) -> Any:
        return prefix + str(value) if value else value

    connections: list[dict[str, Any]] = []
    status_by_conn: dict[str, str] = {}
    errlist: list[Any] = []
    for err in data.get("errlist", []) or []:
        if isinstance(err, dict) and err.get("conn_id"):
            err = {**err, "conn_id": pid(err["conn_id"])}
            status_by_conn[err["conn_id"]] = "requires_reauth" if err.get("code") == "con.auth" else "error"
        errlist.append(err)
    for conn in data.get("connections", []) or []:
        item = dict(conn)
        item["conn_id"] = pid(conn.get("conn_id"))
        item["org_id"] = pid(conn.get("org_id"))
        item["status"] = status_by_conn.get(item["conn_id"], "good")
        connections.append(item)
    known = {c["conn_id"] for c in connections}
    for conn_id, status in status_by_conn.items():
        if conn_id not in known:
            connections.append(
                {"conn_id": conn_id, "name": conn_id, "org_id": conn_id, "org_name": conn_id, "status": status}
            )

    accounts: list[dict[str, Any]] = []
    for acct in data.get("accounts", []) or []:
        item = dict(acct)
        item["id"] = pid(acct.get("id"))
        item["conn_id"] = pid(acct.get("conn_id"))
        org = dict(acct.get("org") or {})
        org["id"] = pid(org.get("id"))
        item["org"] = org
        item["transactions"] = [
            {**tx, "id": pid(tx.get("id"))} for tx in acct.get("transactions", []) or []
        ]
        accounts.append(item)
    return {"connections": connections, "accounts": accounts, "errors": list(data.get("errors", []) or []), "errlist": errlist}
