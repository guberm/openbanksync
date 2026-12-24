"""Plaid provider: Link flow, item storage, balances and incremental transaction sync.

Plaid is the bank connectivity layer for US and Canadian institutions. Items are
stored in SQLite (`plaid_items`); each sync calls `/accounts/get` for fresh
balances and pages through `/transactions/sync` using the stored cursor.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from ..store import Store
from .base import Provider, ProviderError

PLAID_HOSTS = {
    "sandbox": "https://sandbox.plaid.com",
    "development": "https://development.plaid.com",
    "production": "https://production.plaid.com",
}

AUTH_ERROR_CODES = {
    "ITEM_LOGIN_REQUIRED",
    "INVALID_CREDENTIALS",
    "INVALID_MFA",
    "ITEM_LOCKED",
    "ITEM_NOT_FOUND",
    "USER_SETUP_REQUIRED",
    "MFA_NOT_SUPPORTED",
    "INSTITUTION_DOWN",
}


class PlaidError(ProviderError):
    def __init__(self, message: str, code: str | None = None, status_code: int | None = None):
        super().__init__(message)
        self.code = code or ""
        self.status_code = status_code


class PlaidAuthError(PlaidError):
    """The item needs the user to reconnect (Link update mode)."""


def _ts(date_text: str | None) -> int:
    if not date_text:
        return 0
    try:
        dt = datetime.strptime(date_text[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        return 0


def _simplefin_amount(plaid_amount: Any) -> str:
    """Plaid: positive = money leaving the account. SimpleFIN: negative = money leaving."""
    try:
        value = -Decimal(str(plaid_amount))
    except (InvalidOperation, ValueError):
        value = Decimal("0")
    return f"{value:.2f}"


def _now_ts() -> int:
    return int(datetime.now(timezone.utc).timestamp())


class PlaidClient:
    """Thin Plaid REST client. Pass `transport` to test without network."""

    def __init__(
        self,
        client_id: str | None = None,
        secret: str | None = None,
        env: str | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 20.0,
    ):
        self.client_id = client_id if client_id is not None else os.environ.get("PLAID_CLIENT_ID", "")
        self.secret = secret if secret is not None else os.environ.get("PLAID_SECRET", "")
        self.env = env or os.environ.get("PLAID_ENV", "sandbox")
        self.base_url = PLAID_HOSTS.get(self.env, PLAID_HOSTS["sandbox"]).rstrip("/")
        self.timeout = timeout
        self.transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.secret)

    def missing(self) -> list[str]:
        return [name for name, value in (("PLAID_CLIENT_ID", self.client_id), ("PLAID_SECRET", self.secret)) if not value]

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.configured:
            raise ProviderError(f"Plaid provider is not configured; missing: {', '.join(self.missing())}")
        body = {"client_id": self.client_id, "secret": self.secret, **payload}
        try:
            with httpx.Client(timeout=self.timeout, transport=self.transport) as client:
                response = client.post(f"{self.base_url}{path}", json=body)
        except httpx.HTTPError as exc:
            raise PlaidError(f"Plaid request failed: {exc}") from exc
        if response.status_code >= 400:
            try:
                data = response.json()
            except ValueError:
                data = {}
            code = data.get("error_code") or ""
            message = data.get("error_message") or response.text[:200]
            error_cls = PlaidAuthError if code in AUTH_ERROR_CODES else PlaidError
            raise error_cls(
                f"Plaid error {code or response.status_code}: {message}", code=code, status_code=response.status_code
            )
        return response.json()

    # ------------------------------------------------------------------ link
    def create_link_token(self, user_id: str = "openbanksync", client_name: str = "OpenBankSync") -> str:
        payload = {
            "client_name": client_name,
            "language": "en",
            "country_codes": ["US", "CA"],
            "products": ["transactions"],
            "user": {"client_user_id": user_id},
        }
        return self._post("/link/token/create", payload)["link_token"]

    def create_update_link_token(
        self, access_token: str, user_id: str = "openbanksync", client_name: str = "OpenBankSync"
    ) -> str:
        payload = {
            "client_name": client_name,
            "language": "en",
            "access_token": access_token,
            "user": {"client_user_id": user_id},
        }
        return self._post("/link/token/create", payload)["link_token"]

    def exchange_public_token(self, public_token: str) -> dict[str, Any]:
        return self._post("/item/public_token/exchange", {"public_token": public_token})

    def item_get(self, access_token: str) -> dict[str, Any]:
        return self._post("/item/get", {"access_token": access_token}).get("item", {})

    def item_remove(self, access_token: str) -> dict[str, Any]:
        return self._post("/item/remove", {"access_token": access_token})

    def institution_get(self, institution_id: str, country_codes: tuple[str, ...] = ("US", "CA")) -> dict[str, Any]:
        return self._post(
            "/institutions/get_by_id",
            {"institution_id": institution_id, "country_codes": list(country_codes)},
        ).get("institution", {})

    def institutions_search(self, query: str, country_codes: tuple[str, ...] = ("US", "CA")) -> list[dict[str, Any]]:
        data = self._post(
            "/institutions/search",
            {"query": query, "products": ["transactions"], "country_codes": list(country_codes)},
        )
        return data.get("institutions", [])

    # ------------------------------------------------------------------ data
    def accounts_get(self, access_token: str) -> dict[str, Any]:
        return self._post("/accounts/get", {"access_token": access_token})

    def transactions_sync(self, access_token: str, cursor: str | None) -> dict[str, Any]:
        payload: dict[str, Any] = {"access_token": access_token, "count": 500}
        if cursor:
            payload["cursor"] = cursor
        return self._post("/transactions/sync", payload)


class PlaidProvider(Provider):
    name = "plaid"

    def __init__(self, client: PlaidClient | None = None, **client_kwargs: Any):
        self.client = client or PlaidClient(**client_kwargs)

    @property
    def configured(self) -> bool:
        return self.client.configured

    def fetch(self, store: Store | None = None) -> dict[str, Any]:
        raise ProviderError("Plaid data is fetched per stored item during sync(); call sync(store)")

    def sync(self, store: Store) -> dict[str, Any]:
        items = store.list_plaid_items()
        totals: dict[str, Any] = {"connections": 0, "accounts": 0, "transactions": 0, "removed": 0, "errors": 0}
        failures: list[str] = []
        succeeded = 0
        for item in items:
            try:
                counts = self._sync_item(store, item)
            except PlaidAuthError as exc:
                totals["errors"] += 1
                failures.append(f"{item['item_id']}: {exc}")
                store.update_plaid_item(item["item_id"], status="requires_reauth", error_code=exc.code or "REAUTH")
                store.mark_connection_status(item["connection_id"], "requires_reauth")
                continue
            succeeded += 1
            for key, value in counts.items():
                totals[key] = totals.get(key, 0) + value
            store.update_plaid_item(item["item_id"], status="good", error_code=None)
            store.mark_connection_status(item["connection_id"], "good")
        if items and succeeded == 0 and failures:
            raise ProviderError("Plaid sync failed for all items: " + "; ".join(failures))
        return totals

    def _sync_item(self, store: Store, item: dict[str, Any]) -> dict[str, Any]:
        access_token = item["access_token"]
        accounts_resp = self.client.accounts_get(access_token)
        plaid_accounts = accounts_resp.get("accounts", [])

        cursor = item.get("cursor")
        added: list[dict[str, Any]] = []
        modified: dict[str, dict[str, Any]] = {}
        removed: list[str] = []
        while True:
            page = self.client.transactions_sync(access_token, cursor)
            added.extend(page.get("added", []))
            for tx in page.get("modified", []):
                modified[tx["transaction_id"]] = tx
            removed.extend([r["transaction_id"] for r in page.get("removed", []) if r.get("transaction_id")])
            cursor = page.get("next_cursor") or cursor
            if not page.get("has_more"):
                break

        by_account: dict[str, list[dict[str, Any]]] = {}
        seen: set[str] = set()
        for tx in [*added, *modified.values()]:
            tx_id = "plaid_" + tx["transaction_id"]
            if tx_id in seen:
                continue
            seen.add(tx_id)
            pending = bool(tx.get("pending"))
            date_text = tx.get("date") or tx.get("authorized_date") or "1970-01-01"
            transacted = _ts(tx.get("authorized_date") or date_text)
            by_account.setdefault(tx["account_id"], []).append(
                {
                    "id": tx_id,
                    "posted": 0 if pending else _ts(date_text),
                    "transacted_at": transacted,
                    "amount": _simplefin_amount(tx.get("amount", 0)),
                    "description": tx.get("name") or "",
                    "payee": tx.get("merchant_name") or tx.get("name") or "",
                    "memo": "",
                    "pending": pending,
                }
            )

        connection_id = item["connection_id"]
        inst_name = item.get("institution_name") or "Plaid item"
        payload_accounts: list[dict[str, Any]] = []
        for account in plaid_accounts:
            balances = account.get("balances") or {}
            currency = balances.get("iso_currency_code") or balances.get("unofficial_currency_code") or "USD"
            current = balances.get("current")
            available = balances.get("available")
            payload_accounts.append(
                {
                    "id": "plaid_" + account["account_id"],
                    "conn_id": connection_id,
                    "name": account.get("name") or account.get("official_name") or "Account",
                    "currency": currency,
                    "account_type": account.get("subtype") or account.get("type"),
                    "mask": account.get("mask"),
                    "balance": "0" if current is None else f"{Decimal(str(current)):.2f}",
                    "available-balance": None if available is None else f"{Decimal(str(available)):.2f}",
                    "balance-date": _now_ts(),
                    "transactions": by_account.get(account["account_id"], []),
                }
            )

        payload = {
            "connections": [
                {
                    "conn_id": connection_id,
                    "name": inst_name,
                    "org_id": item.get("institution_id") or connection_id,
                    "org_name": inst_name,
                }
            ],
            "accounts": payload_accounts,
        }
        counts = store.upsert_snapshot(payload, provider=self.name)
        removed_ids = ["plaid_" + tx_id for tx_id in removed]
        removed_count = store.delete_transactions(removed_ids) if removed_ids else 0
        store.update_plaid_item(item["item_id"], cursor=cursor)
        store.update_connection(connection_id, last_sync_at=_now_ts(), status="good")
        return {"accounts": counts["accounts"], "transactions": counts["transactions"], "removed": removed_count}

    # ------------------------------------------------------- link management
    def exchange_and_store(
        self,
        store: Store,
        public_token: str,
        institution_id: str | None = None,
        institution_name: str | None = None,
        country_codes: tuple[str, ...] = ("US", "CA"),
    ) -> dict[str, Any]:
        """Exchange a Plaid public_token from Link and persist the new item."""
        if not self.configured:
            raise ProviderError(f"Plaid provider is not configured; missing: {', '.join(self.client.missing())}")
        exchanged = self.client.exchange_public_token(public_token)
        item_id = exchanged["item_id"]
        access_token = exchanged["access_token"]
        if not institution_id:
            try:
                item = self.client.item_get(access_token)
                institution_id = item.get("institution_id")
            except PlaidError:
                institution_id = None
        if not institution_name and institution_id:
            try:
                inst = self.client.institution_get(institution_id, country_codes)
                institution_name = inst.get("name")
            except PlaidError:
                institution_name = None
        name = institution_name or institution_id or "Plaid item"
        connection_id = "plaid_" + item_id
        return store.add_plaid_item(item_id, access_token, connection_id, institution_id, name)

    def update_link_token(self, store: Store, item_id: str) -> str:
        """Create a Link update-mode token to repair a requires_reauth item."""
        item = store.get_plaid_item(item_id)
        if item is None:
            raise KeyError(f"unknown plaid item: {item_id}")
        return self.client.create_update_link_token(item["access_token"])

    def remove_item(self, store: Store, item_id: str) -> bool:
        item = store.get_plaid_item(item_id)
        if item is None:
            return False
        try:
            self.client.item_remove(item["access_token"])
        except PlaidError:
            pass
        return store.remove_plaid_item(item_id)
