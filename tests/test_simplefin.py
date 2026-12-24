"""SimpleFIN protocol tests: info, claim exchange, accounts, filters, auth."""

from __future__ import annotations

import base64

from .conftest import make_grant


def _auth_header(access_url: str) -> dict[str, str]:
    # http://id:secret@host/simplefin -> Basic id:secret
    host_start = access_url.index("://") + 3
    creds = access_url[host_start:].split("@", 1)[0]
    token = base64.b64encode(creds.encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _claim(client, setup_token):
    claim_url = base64.b64decode(setup_token).decode()
    path = claim_url.split("127.0.0.1:8787", 1)[1]
    response = client.post(path)
    assert response.status_code == 200, response.text
    return response.text.strip()


def test_info(client):
    response = client.get("/simplefin/info")
    assert response.status_code == 200
    assert response.text.splitlines() == ["1", "2"]


def test_create_redirects(client):
    response = client.get("/simplefin/create", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].endswith("/ui")


def test_claim_once(app, client):
    _grant, setup_token = make_grant(app)
    access_url = _claim(client, setup_token)
    assert access_url.startswith("http://obs_")
    assert "@127.0.0.1:8787/simplefin" in access_url

    claim_url = base64.b64decode(setup_token).decode()
    second = client.post(claim_url.split("127.0.0.1:8787", 1)[1])
    assert second.status_code == 403


def test_invalid_claim_token(client):
    response = client.post("/simplefin/claim/not-a-real-token")
    assert response.status_code == 403
    assert "Forbidden" in response.text


def test_accounts_superset(app, client):
    _grant, setup_token = make_grant(app)
    headers = _auth_header(_claim(client, setup_token))
    response = client.get("/simplefin/accounts?version=2", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data["errors"] == []
    assert data["errlist"] == []
    assert len(data["connections"]) == 1
    conn = data["connections"][0]
    assert conn["conn_id"] == "demo_bank"
    assert conn["org_name"] == "Demo Credit Union"

    accounts = {a["id"]: a for a in data["accounts"]}
    assert set(accounts) == {"demo_chequing", "demo_visa"}
    chequing = accounts["demo_chequing"]
    assert chequing["balance"] == "1234.56"
    assert isinstance(chequing["balance"], str)
    assert chequing["balance-date"] == 1798012800
    assert chequing["org"]["name"] == "Demo Credit Union"
    assert chequing["conn_id"] == "demo_bank"
    # pending excluded by default
    tx_ids = [t["id"] for t in chequing["transactions"]]
    assert tx_ids == ["demo_tx_2", "demo_tx_1"]
    for tx in chequing["transactions"]:
        for key in ("id", "posted", "amount", "description", "payee", "memo", "transacted_at", "pending"):
            assert key in tx
        assert tx["payee"]


def test_pending_parameter(app, client):
    _grant, setup_token = make_grant(app)
    headers = _auth_header(_claim(client, setup_token))
    data = client.get("/simplefin/accounts?pending=1", headers=headers).json()
    chequing = {a["id"]: a for a in data["accounts"]}["demo_chequing"]
    assert "demo_tx_3" in [t["id"] for t in chequing["transactions"]]
    pending_tx = [t for t in chequing["transactions"] if t["id"] == "demo_tx_3"][0]
    assert pending_tx["pending"] is True
    assert pending_tx["posted"] == 0


def test_balances_only_omits_transactions(app, client):
    _grant, setup_token = make_grant(app)
    headers = _auth_header(_claim(client, setup_token))
    data = client.get("/simplefin/accounts?balances-only=1", headers=headers).json()
    for account in data["accounts"]:
        assert "transactions" not in account


def test_date_range_filter(app, client):
    _grant, setup_token = make_grant(app)
    headers = _auth_header(_claim(client, setup_token))
    data = client.get("/simplefin/accounts?start-date=1797931800", headers=headers).json()
    chequing = {a["id"]: a for a in data["accounts"]}["demo_chequing"]
    assert [t["id"] for t in chequing["transactions"]] == ["demo_tx_2"]


def test_account_parameter_and_scope(app, client):
    _grant, setup_token = make_grant(app)
    headers = _auth_header(_claim(client, setup_token))
    data = client.get("/simplefin/accounts?account=demo_visa", headers=headers).json()
    assert [a["id"] for a in data["accounts"]] == ["demo_visa"]

    # A scoped grant cannot widen scope by asking for another account.
    _scoped, scoped_token = make_grant(app, scope=["demo_visa"])
    scoped_headers = _auth_header(_claim(client, scoped_token))
    data = client.get("/simplefin/accounts", headers=scoped_headers).json()
    assert [a["id"] for a in data["accounts"]] == ["demo_visa"]
    data = client.get("/simplefin/accounts?account=demo_chequing", headers=scoped_headers).json()
    assert data["accounts"] == []


def test_bad_auth_returns_403_account_set(client):
    response = client.get("/simplefin/accounts", headers={"Authorization": "Basic " + base64.b64encode(b"obs_nope:wrong").decode()})
    assert response.status_code == 403
    data = response.json()
    assert data["accounts"] == []
    assert data["errlist"][0]["code"] == "gen.auth"


def test_requires_reauth_surfaces_con_auth(app, client):
    app.state.store.mark_connection_status("demo_bank", "requires_reauth")
    _grant, setup_token = make_grant(app)
    headers = _auth_header(_claim(client, setup_token))
    data = client.get("/simplefin/accounts", headers=headers).json()
    assert len(data["accounts"]) == 2  # healthy data still ships
    assert data["errlist"][0]["code"] == "con.auth"
    assert data["errlist"][0]["msg"].startswith("Connection to Demo Credit Union may need attention")
    assert data["errors"] == ["Connection to Demo Credit Union may need attention"]


def test_connection_errors_without_accounts_surface_in_errlist(app, client):
    app.state.store.mark_connection_status("demo_bank", "error")
    app.state.store.upsert_snapshot(
        {
            "connections": [
                {"conn_id": "tangerine", "name": "Tangerine", "status": "error"},
                {"conn_id": "oldbank", "name": "Old Bank", "status": "requires_reauth"},
                {"conn_id": "hidden", "name": "Hidden Good", "status": "good"},
            ],
            "accounts": [],
        },
        provider="simplefin",
    )
    _grant, setup_token = make_grant(app)
    headers = _auth_header(_claim(client, setup_token))
    data = client.get("/simplefin/accounts", headers=headers).json()
    names = {c["name"] for c in data["connections"]}
    assert {"Demo Credit Union", "Tangerine", "Old Bank"} <= names
    assert "Hidden Good" not in names
    codes = {e["conn_id"]: e["code"] for e in data["errlist"]}
    assert codes["demo_bank"] == "act.failed"
    assert codes["tangerine"] == "act.failed"
    assert codes["oldbank"] == "con.auth"
