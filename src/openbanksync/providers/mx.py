"""MX Platform API provider: Connect Widget, accounts, balances and transactions.

MX is used as the second aggregator for institutions that Plaid does not cover
(for example MBNA Canada). The provider creates a single MX user, opens the
hosted Connect Widget so MX handles bank credentials, then pulls members,
accounts and transactions through the Platform API.
"""

from __future__ import annotations

import base64
import os
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from ..store import Store
from .base import Provider, ProviderError

MX_HOSTS = {
    "development": "https://int-api.mx.com",
    "int": "https://int-api.mx.com",
    "production": "https://api.mx.com",
}

MX_API_VERSION = "v20260929"

REAUTH_STATUSES = {
    "CHALLENGED",
    "DENIED",
    "PREVENTED",
    "REJECTED",
    "LOCKED",
    "IMPEDED",
    "EXPIRED",
    "RECONNECTED",
}


class MxError(ProviderError):
    def __init__(self, message: str, code: str | None = None, status_code: int | None = None):
        super().__init__(message)
        self.code = code or ""
        self.status_code = status_code


def _ts(value: Any) -> int:
    if not value:
        return 0
    text = str(value)
    try:
        if len(text) <= 10:
            dt = datetime.strptime(text[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        else:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        return 0


def _money(value: Any) -> str:
    try:
        amount = Decimal(str(value if value is not None else 0))
    except (InvalidOperation, ValueError):
        amount = Decimal("0")
    return f"{amount:.2f}"


def _mask(value: Any) -> str | None:
    if not value:
        return None
    text = str(value)
    return text[-4:]


def _member_name(member: dict[str, Any]) -> str:
    inst = member.get("institution") or {}
    return str(member.get("name") or inst.get("name") or "MX member")


def _member_status(member: dict[str, Any]) -> str:
    status = str((member.get("member_status") or {}).get("status") or "").upper()
    if status == "CONNECTED":
        return "good"
    if status in REAUTH_STATUSES:
        return "requires_reauth"
    return "error"


class MxClient:
    """Thin MX Platform API client. Pass `transport` to test without network."""

    def __init__(
        self,
        client_id: str | None = None,
        api_key: str | None = None,
        env: str | None = None,
        api_version: str | None = None,
        user_id: str | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 20.0,
    ):
        self.client_id = client_id if client_id is not None else os.environ.get("MX_CLIENT_ID", "")
        self.api_key = api_key if api_key is not None else os.environ.get("MX_API_KEY", "")
        self.env = env or os.environ.get("MX_ENV", "development")
        self.api_version = api_version or os.environ.get("MX_API_VERSION", MX_API_VERSION)
        self.user_id = user_id or os.environ.get("MX_USER_ID", "openbanksync")
        self.base_url = MX_HOSTS.get(self.env, MX_HOSTS["development"]).rstrip("/")
        self.timeout = timeout
        self.transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.api_key)

    def missing(self) -> list[str]:
        return [name for name, value in (("MX_CLIENT_ID", self.client_id), ("MX_API_KEY", self.api_key)) if not value]

    def _headers(self) -> dict[str, str]:
        token = base64.b64encode(f"{self.client_id}:{self.api_key}".encode()).decode()
        return {
            "Accept": "application/json",
            "Accept-Version": self.api_version,
            "Authorization": f"Basic {token}",
        }

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.configured:
            raise ProviderError(f"MX provider is not configured; missing: {', '.join(self.missing())}")
        try:
            with httpx.Client(timeout=self.timeout, transport=self.transport, headers=self._headers()) as client:
                response = client.request(method, f"{self.base_url}{path}", json=payload)
        except httpx.HTTPError as exc:
            raise MxError(f"MX request failed: {exc}") from exc
        if response.status_code >= 400:
            try:
                data = response.json()
            except ValueError:
                data = {}
            error = data.get("error") if isinstance(data, dict) else None
            if not isinstance(error, dict):
                error = {}
            message = error.get("message") or data.get("message") or response.text[:200]
            code = str(error.get("error_code") or error.get("code") or response.status_code)
            raise MxError(f"MX error {code}: {message}", code=code, status_code=response.status_code)
        return response.json()

    def _get_paginated(self, path: str, key: str, per_page: int = 100) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page = 1
        while True:
            data = self._request("GET", f"{path}?page={page}&per_page={per_page}")
            items.extend(data.get(key) or [])
            total_pages = int(((data.get("pagination") or {}).get("total_pages")) or 1)
            if page >= total_pages:
                return items
            page += 1

    def create_user(self) -> dict[str, Any]:
        data = self._request("POST", "/users", {"user": {"id": self.user_id}})
        return data.get("user") or {}

    def list_members(self, user_guid: str) -> list[dict[str, Any]]:
        return self._get_paginated(f"/users/{user_guid}/members", "members")

    def list_accounts(self, user_guid: str) -> list[dict[str, Any]]:
        return self._get_paginated(f"/users/{user_guid}/accounts", "accounts")

    def list_transactions(self, user_guid: str) -> list[dict[str, Any]]:
        return self._get_paginated(f"/users/{user_guid}/transactions", "transactions")

    def widget_url(self, user_guid: str) -> str:
        payload = {
            "widget_url": {
                "widget_type": "connect_widget",
                "data_request": {"products": ["transactions"]},
                "iso_country_code": ["US", "CA"],
            }
        }
        data = self._request("POST", f"/users/{user_guid}/widget_urls", payload)
        widget = data.get("widget_url") or {}
        return str(widget.get("url") or "")


class MxProvider(Provider):
    name = "mx"
    USER_SETTING = "mx_user_guid"

    def __init__(self, client: MxClient | None = None, **client_kwargs: Any):
        self.client = client or MxClient(**client_kwargs)

    @property
    def configured(self) -> bool:
        return self.client.configured

    def _require_configured(self) -> None:
        if not self.configured:
            raise ProviderError(f"MX provider is not configured; missing: {', '.join(self.client.missing())}")

    def ensure_user(self, store: Store) -> str:
        self._require_configured()
        existing = store.get_setting(self.USER_SETTING)
        if existing:
            return existing
        user = self.client.create_user()
        guid = str(user.get("guid") or "")
        if not guid:
            raise MxError("MX create user response did not include a guid")
        store.set_setting(self.USER_SETTING, guid)
        return guid

    def widget_url(self, store: Store) -> str:
        user_guid = self.ensure_user(store)
        url = self.client.widget_url(user_guid)
        if not url:
            raise MxError("MX widget URL response did not include a url")
        return url

    def fetch(self, store: Store | None = None) -> dict[str, Any]:
        raise ProviderError("MX data is fetched per MX user during sync(); call sync(store)")

    def sync(self, store: Store) -> dict[str, Any]:
        user_guid = self.ensure_user(store)
        members = self.client.list_members(user_guid)
        accounts = self.client.list_accounts(user_guid)
        transactions = self.client.list_transactions(user_guid)

        connections: list[dict[str, Any]] = []
        member_guids: set[str] = set()
        for member in members:
            guid = str(member.get("guid") or "")
            if not guid:
                continue
            member_guids.add(guid)
            connections.append(
                {
                    "conn_id": "mx_" + guid,
                    "name": _member_name(member),
                    "org_id": (member.get("institution") or {}).get("guid") or guid,
                    "org_name": (member.get("institution") or {}).get("name") or _member_name(member),
                    "status": _member_status(member),
                }
            )

        tx_by_account: dict[str, list[dict[str, Any]]] = {}
        for tx in transactions:
            account_guid = str((tx.get("account") or {}).get("guid") or "")
            if not account_guid:
                continue
            details = tx.get("details") or {}
            status = str(tx.get("status") or "").upper()
            pending = status != "POSTED"
            description = str(tx.get("description") or "")
            merchant = tx.get("merchant") or {}
            date_text = tx.get("date") or details.get("posted_at") or details.get("transacted_at")
            tx_by_account.setdefault(account_guid, []).append(
                {
                    "id": "mx_" + str(tx.get("guid") or tx.get("id") or ""),
                    "posted": 0 if pending else _ts(date_text),
                    "transacted_at": _ts(details.get("transacted_at") or tx.get("date") or details.get("posted_at")),
                    "amount": _money(tx.get("amount")),
                    "description": description,
                    "payee": str(merchant.get("name") or description),
                    "memo": str(details.get("memo") or ""),
                    "pending": pending,
                }
            )

        payload_accounts: list[dict[str, Any]] = []
        for account in accounts:
            guid = str(account.get("guid") or "")
            if not guid:
                continue
            member_guid = str((account.get("member") or {}).get("guid") or "")
            if member_guid and member_guid not in member_guids:
                continue
            balances = account.get("balances") or {}
            feed = account.get("feed") or {}
            current = account.get("current_balance")
            if current is None:
                current = balances.get("balance")
            available = balances.get("available_balance")
            mask = account.get("account_number_display") or feed.get("account_number")
            payload_accounts.append(
                {
                    "id": "mx_" + guid,
                    "conn_id": "mx_" + member_guid,
                    "name": account.get("name") or account.get("nickname") or "Account",
                    "currency": account.get("currency_code") or feed.get("currency_code") or "USD",
                    "account_type": account.get("subtype") or account.get("type"),
                    "mask": _mask(mask),
                    "balance": _money(current),
                    "available-balance": None if available is None else _money(available),
                    "balance-date": _ts(account.get("mx_record", {}).get("updated_at")),
                    "transactions": tx_by_account.get(guid, []),
                }
            )

        payload = {"connections": connections, "accounts": payload_accounts}
        return store.upsert_snapshot(payload, provider=self.name)
