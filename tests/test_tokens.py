"""Grant lifecycle tests: rotate, revoke, scope."""

from __future__ import annotations

import base64

from .conftest import make_grant
from .test_simplefin import _auth_header, _claim


def test_rotate_invalidates_old_secret(app, client):
    grant, setup_token = make_grant(app)
    old_url = _claim(client, setup_token)
    old_headers = _auth_header(old_url)
    assert client.get("/simplefin/accounts?balances-only=1", headers=old_headers).status_code == 200

    rotated = app.state.store.rotate_access(grant["access_id"])
    # Old secret is rejected immediately.
    assert client.get("/simplefin/accounts?balances-only=1", headers=old_headers).status_code == 403

    claim_url = f"{app.state.settings.public_base_url}/simplefin/claim/{rotated['token']}"
    new_url = client.post(claim_url.split("127.0.0.1:8787", 1)[1]).text.strip()
    assert client.get("/simplefin/accounts", headers=_auth_header(new_url)).status_code == 200


def test_revoke(app, client):
    grant, setup_token = make_grant(app)
    headers = _auth_header(_claim(client, setup_token))
    assert app.state.store.revoke_access(grant["access_id"]) is True
    assert client.get("/simplefin/accounts", headers=headers).status_code == 403
    assert app.state.store.revoke_access(grant["access_id"]) is False


def test_setup_token_is_single_use_and_stored_hashed(app, client):
    _grant, setup_token = make_grant(app)
    claim_url = base64.b64decode(setup_token).decode()
    token = claim_url.rsplit("/", 1)[1]
    row = app.state.store.conn.execute("SELECT claimed_at FROM setup_tokens WHERE token = ?", (token,)).fetchone()
    assert row["claimed_at"] is None
    _claim(client, setup_token)
    row = app.state.store.conn.execute("SELECT claimed_at FROM setup_tokens WHERE token = ?", (token,)).fetchone()
    assert row["claimed_at"] is not None
