"""MX Platform provider tests using a mocked HTTP transport."""

from __future__ import annotations

import json

import httpx
import pytest

from openbanksync.providers import MxError, MxProvider, ProviderError
from openbanksync.providers.mx import MxClient, _mask, _member_name, _member_status, _money, _ts
from openbanksync.store import Store


def _json(response: httpx.Response, payload: dict) -> httpx.Response:
    return httpx.Response(200, json=payload, request=response.request)


def test_mx_helpers_and_client_configuration(monkeypatch):
    assert _ts(None) == 0
    assert _ts("2024-12-20") == 1734652800
    assert _ts("2024-12-20T12:00:00Z") == 1734696000
    assert _ts("2024-12-20T12:00:00") == 1734696000
    assert _ts("not-a-date") == 0
    assert _money("12.3") == "12.30"
    assert _money(None) == "0.00"
    assert _money("not-a-number") == "0.00"
    assert _mask(None) is None
    assert _mask("**** 3318") == "3318"
    assert _member_name({"name": "Named"}) == "Named"
    assert _member_name({"institution": {"name": "Institution"}}) == "Institution"
    assert _member_name({}) == "MX member"
    assert _member_status({"member_status": {"status": "CONNECTED"}}) == "good"
    assert _member_status({"member_status": {"status": "CHALLENGED"}}) == "requires_reauth"
    assert _member_status({"member_status": {"status": "DEGRADED"}}) == "error"

    for name in ("MX_CLIENT_ID", "MX_API_KEY", "MX_ENV", "MX_API_VERSION", "MX_USER_ID"):
        monkeypatch.delenv(name, raising=False)
    defaults = MxClient()
    assert defaults.configured is False
    assert defaults.missing() == ["MX_CLIENT_ID", "MX_API_KEY"]
    assert defaults.env == "development"
    assert defaults.api_version == "v20260929"
    assert defaults.user_id == "openbanksync"
    assert defaults.base_url == "https://int-api.mx.com"

    monkeypatch.setenv("MX_CLIENT_ID", "cid")
    monkeypatch.setenv("MX_API_KEY", "key")
    monkeypatch.setenv("MX_ENV", "production")
    from_env = MxClient()
    assert from_env.configured is True
    assert from_env.base_url == "https://api.mx.com"

    explicit = MxClient(client_id="c", api_key="k", env="int", api_version="v1", user_id="me")
    assert explicit.base_url == "https://int-api.mx.com"
    assert explicit.api_version == "v1"
    assert explicit.user_id == "me"
    assert explicit._headers()["Accept-Version"] == "v1"
    assert explicit._headers()["Authorization"].startswith("Basic ")
    unknown = MxClient(client_id="c", api_key="k", env="staging")
    assert unknown.base_url == "https://int-api.mx.com"


def test_mx_request_errors():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(500, text="boom", request=request)
    )
    client = MxClient(client_id="cid", api_key="key", transport=transport)
    with pytest.raises(MxError) as exc:
        client._request("GET", "/users")
    assert exc.value.code == "500"
    assert exc.value.status_code == 500
    assert "boom" in str(exc.value)

    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            401, json={"error": {"error_code": "AUTH", "message": "bad key"}}, request=request
        )
    )
    client = MxClient(client_id="cid", api_key="key", transport=transport)
    with pytest.raises(MxError) as exc:
        client._request("GET", "/users")
    assert exc.value.code == "AUTH"
    assert "bad key" in str(exc.value)

    transport = httpx.MockTransport(
        lambda request: httpx.Response(400, json={"error": "nope", "message": "plain"}, request=request)
    )
    client = MxClient(client_id="cid", api_key="key", transport=transport)
    with pytest.raises(MxError) as exc:
        client._request("GET", "/users")
    assert "plain" in str(exc.value)

    def fail(request):
        raise httpx.ConnectError("offline", request=request)

    client = MxClient(client_id="cid", api_key="key", transport=httpx.MockTransport(fail))
    with pytest.raises(MxError, match="MX request failed"):
        client._request("GET", "/users")

    unconfigured = MxClient(client_id="", api_key="", transport=transport)
    with pytest.raises(ProviderError, match="MX provider is not configured"):
        unconfigured._request("GET", "/users")


def test_mx_client_pagination_user_and_widget():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        assert request.headers["Accept-Version"] == "v20260929"
        assert request.headers["Authorization"].startswith("Basic ")
        if request.url.path == "/users":
            return httpx.Response(200, json={"user": {"guid": "USR-1"}}, request=request)
        if request.url.path == "/users/USR-1/members":
            page = request.url.params.get("page")
            entries = [{"guid": f"MBR-{page}"}]
            return httpx.Response(
                200,
                json={"members": entries, "pagination": {"total_pages": 2 if page == "1" else 2}},
                request=request,
            )
        if request.url.path == "/users/USR-1/accounts":
            return httpx.Response(200, json={"accounts": [{"guid": "ACT-1"}]}, request=request)
        if request.url.path == "/users/USR-1/transactions":
            return httpx.Response(200, json={"transactions": [{"guid": "TRN-1"}]}, request=request)
        if request.url.path == "/users/USR-1/widget_urls":
            payload = json.loads(request.content)
            assert payload["widget_url"]["widget_type"] == "connect_widget"
            return httpx.Response(
                200, json={"widget_url": {"url": "https://widget.mx.test/connect"}}, request=request
            )
        raise AssertionError(request.url)

    client = MxClient(client_id="cid", api_key="key", transport=httpx.MockTransport(handler))
    assert client.create_user() == {"guid": "USR-1"}
    assert [m["guid"] for m in client.list_members("USR-1")] == ["MBR-1", "MBR-2"]
    assert client.list_accounts("USR-1") == [{"guid": "ACT-1"}]
    assert client.list_transactions("USR-1") == [{"guid": "TRN-1"}]
    assert client.widget_url("USR-1") == "https://widget.mx.test/connect"
    assert calls.count("GET /users/USR-1/members") == 2

    empty = MxClient(
        client_id="cid",
        api_key="key",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"widget_url": {}}, request=request)
        ),
    )
    assert empty.widget_url("USR-1") == ""
    no_user = MxClient(
        client_id="cid",
        api_key="key",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={}, request=request)
        ),
    )
    assert no_user.create_user() == {}


def test_mx_provider_ensure_user_widget_and_errors(tmp_path):
    store = Store(tmp_path / "mx-provider.db")
    unconfigured = MxProvider(client_id="", api_key="")
    assert unconfigured.configured is False
    with pytest.raises(ProviderError, match="MX provider is not configured"):
        unconfigured.ensure_user(store)
    with pytest.raises(ProviderError, match="call sync"):
        unconfigured.fetch(store)

    class FakeClient:
        configured = True

        def __init__(self):
            self.created = 0

        def missing(self):
            return []

        def create_user(self):
            self.created += 1
            return {}

        def widget_url(self, user_guid):
            return ""

    fake = FakeClient()
    provider = MxProvider(client=fake)  # type: ignore[arg-type]
    assert provider.configured is True
    with pytest.raises(MxError, match="did not include a guid"):
        provider.ensure_user(store)
    assert fake.created == 1

    fake.create_user = lambda: {"guid": "USR-1"}  # type: ignore[method-assign]
    assert provider.ensure_user(store) == "USR-1"
    assert store.get_setting("mx_user_guid") == "USR-1"
    assert provider.ensure_user(store) == "USR-1"
    assert fake.created == 1
    with pytest.raises(MxError, match="did not include a url"):
        provider.widget_url(store)

    fake.widget_url = lambda user_guid: "https://widget.mx.test/connect"  # type: ignore[method-assign]
    assert provider.widget_url(store) == "https://widget.mx.test/connect"
    assert store.get_setting("mx_user_guid") == "USR-1"


def test_mx_provider_sync_members_accounts_and_transactions(tmp_path):
    store = Store(tmp_path / "mx-sync.db")
    store.set_setting("mx_user_guid", "USR-1")

    class FakeClient:
        configured = True

        def missing(self):
            return []

        def list_members(self, user_guid):
            assert user_guid == "USR-1"
            return [
                {
                    "guid": "MBR-good",
                    "name": "MBNA",
                    "institution": {"guid": "INS-1", "name": "MBNA Canada"},
                    "member_status": {"status": "CONNECTED"},
                },
                {
                    "guid": "MBR-challenged",
                    "institution": {"name": "MBNA Challenge"},
                    "member_status": {"status": "CHALLENGED"},
                },
                {
                    "guid": "MBR-error",
                    "member_status": {"status": "DEGRADED"},
                },
                {
                    "guid": "",
                    "name": "Skipped",
                },
            ]

        def list_accounts(self, user_guid):
            assert user_guid == "USR-1"
            return [
                {
                    "guid": "ACT-good",
                    "member": {"guid": "MBR-good"},
                    "name": "MBNA Card",
                    "subtype": "CREDIT_CARD",
                    "account_number_display": "**** 3318",
                    "current_balance": 123.4,
                    "balances": {"available_balance": None},
                    "currency_code": "CAD",
                    "mx_record": {"updated_at": "2024-12-20T12:00:00Z"},
                },
                {
                    "guid": "ACT-fallback",
                    "member": {"guid": "MBR-good"},
                    "nickname": "Fallback Card",
                    "balances": {"balance": 55, "available_balance": 10},
                    "feed": {"currency_code": "CAD", "account_number": "00001234"},
                },
                {
                    "guid": "ACT-orphan",
                    "name": "Orphan",
                    "balances": {},
                },
                {
                    "guid": "ACT-unknown",
                    "member": {"guid": "MBR-unknown"},
                    "name": "Skipped Unknown",
                },
                {
                    "guid": "",
                    "name": "Skipped No Guid",
                },
            ]

        def list_transactions(self, user_guid):
            assert user_guid == "USR-1"
            return [
                {
                    "guid": "TRN-1",
                    "account": {"guid": "ACT-good"},
                    "amount": -12.34,
                    "date": "2024-12-20",
                    "description": "COFFEE",
                    "status": "POSTED",
                    "merchant": {"name": "Coffee Shop"},
                    "details": {"memo": "morning", "transacted_at": "2024-12-19T12:00:00Z"},
                },
                {
                    "guid": "TRN-2",
                    "account": {"guid": "ACT-good"},
                    "amount": 5,
                    "date": "2024-12-21",
                    "description": "PENDING",
                    "status": "PENDING",
                    "details": {"posted_at": "2024-12-21T12:00:00Z"},
                },
                {
                    "guid": "TRN-3",
                    "account": {"guid": "ACT-fallback"},
                    "amount": "not-a-number",
                    "date": "",
                    "description": "NO DATE",
                    "status": "POSTED",
                },
                {
                    "guid": "TRN-orphan",
                    "account": {"guid": "ACT-orphan"},
                    "amount": 1,
                    "description": "ORPHAN",
                    "status": "POSTED",
                },
                {
                    "id": "TRN-noid",
                    "account": {"guid": "ACT-good"},
                    "amount": 2,
                    "description": "NO GUID",
                    "status": "POSTED",
                },
                {
                    "guid": "TRN-skip",
                    "account": {},
                    "amount": 3,
                    "description": "SKIPPED",
                    "status": "POSTED",
                },
            ]

    provider = MxProvider(client=FakeClient())  # type: ignore[arg-type]
    counts = provider.sync(store)
    assert counts == {"connections": 4, "accounts": 3, "transactions": 5}
    assert store.get_connection("mx_MBR-good")["status"] == "good"
    assert store.get_connection("mx_MBR-challenged")["status"] == "requires_reauth"
    assert store.get_connection("mx_MBR-error")["status"] == "error"
    assert store.get_connection("mx_MBR-challenged")["name"] == "MBNA Challenge"
    assert store.get_connection("mx_MBR-error")["name"] == "MX member"
    assert store.get_connection("mx_MBR-good")["provider"] == "mx"
    assert store.get_connection("mx_")["name"] == "Unknown institution"

    accounts = {account["id"]: account for account in store.list_accounts()}
    good = accounts["mx_ACT-good"]
    assert good["balance"] == "123.40"
    assert good["available_balance"] is None
    assert good["currency"] == "CAD"
    assert good["account_type"] == "CREDIT_CARD"
    assert good["mask"] == "3318"
    fallback = accounts["mx_ACT-fallback"]
    assert fallback["balance"] == "55.00"
    assert fallback["available_balance"] == "10.00"
    assert fallback["name"] == "Fallback Card"
    assert accounts["mx_ACT-orphan"]["name"] == "Orphan"

    transactions = {
        tx["id"]: tx
        for tx in store.list_transactions(
            ["mx_ACT-good", "mx_ACT-fallback", "mx_ACT-orphan"], include_pending=True
        )
    }
    assert transactions["mx_TRN-1"]["amount"] == "-12.34"
    assert transactions["mx_TRN-1"]["pending"] == 0
    assert transactions["mx_TRN-1"]["payee"] == "Coffee Shop"
    assert transactions["mx_TRN-1"]["memo"] == "morning"
    assert transactions["mx_TRN-2"]["pending"] == 1
    assert transactions["mx_TRN-2"]["posted"] == 0
    assert transactions["mx_TRN-2"]["payee"] == "PENDING"
    assert transactions["mx_TRN-3"]["amount"] == "0.00"
    assert transactions["mx_TRN-noid"]["id"] == "mx_TRN-noid"


def test_mx_provider_sync_via_sync_and_record(tmp_path, monkeypatch):
    from openbanksync.sync import provider_configured, sync_and_record

    monkeypatch.setenv("MX_CLIENT_ID", "cid")
    monkeypatch.setenv("MX_API_KEY", "key")
    store = Store(tmp_path / "mx-sync-record.db")
    assert provider_configured(store, "mx") is False
    store.set_setting("mx_user_guid", "USR-1")
    assert provider_configured(store, "mx") is True

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/users/USR-1/members":
            return httpx.Response(200, json={"members": []}, request=request)
        if request.url.path == "/users/USR-1/accounts":
            return httpx.Response(200, json={"accounts": []}, request=request)
        if request.url.path == "/users/USR-1/transactions":
            return httpx.Response(200, json={"transactions": []}, request=request)
        raise AssertionError(request.url)

    result = sync_and_record(store, "mx", transport=httpx.MockTransport(handler))
    assert result["status"] == "ok"
    assert result["synced"] == {"connections": 0, "accounts": 0, "transactions": 0}
