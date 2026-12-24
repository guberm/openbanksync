"""Auth helper tests: UI session cookies and API-key scopes."""

from __future__ import annotations

import base64

from openbanksync.auth import (
    check_password,
    current_scopes,
    make_session,
    require_scope,
    reset_scopes,
    set_scopes,
    verify_session,
)
from openbanksync.config import Settings
from openbanksync.store import ALL_SCOPES, Store


def _settings(tmp_path, password="pw", secret="signing-key"):
    return Settings(database_path=tmp_path / "a.db", public_base_url="http://x", admin_password=password, secret_key=secret)


def test_session_cookie_roundtrip_and_tamper(tmp_path):
    settings = _settings(tmp_path)
    cookie = make_session(settings)
    assert verify_session(settings, cookie) is True
    assert verify_session(settings, None) is False
    assert verify_session(settings, cookie[:-2] + "xx") is False
    assert verify_session(settings, "not-base64!!") is False
    raw = base64.urlsafe_b64decode(cookie.encode()).decode()
    assert raw.count(".") == 2


def test_session_uses_password_derived_key_when_secret_missing(tmp_path):
    settings = _settings(tmp_path, secret="")
    cookie = make_session(settings)
    assert verify_session(settings, cookie) is True
    other = Settings(
        database_path=tmp_path / "b.db", public_base_url="http://x", admin_password="other", secret_key=""
    )
    assert verify_session(other, cookie) is False


def test_unlocked_settings_allow_everything(tmp_path):
    settings = _settings(tmp_path, password="")
    assert settings.ui_locked is False
    assert verify_session(settings, None) is True
    assert check_password(settings, "") is True


def test_check_password(tmp_path):
    settings = _settings(tmp_path)
    assert check_password(settings, "pw") is True
    assert check_password(settings, "wrong") is False


def test_scope_context_helpers():
    assert current_scopes() == set(ALL_SCOPES)
    require_scope("admin")
    token = set_scopes(["read"])
    try:
        assert current_scopes() == {"read"}
        require_scope("read")
        try:
            require_scope("sync")
        except PermissionError as exc:
            assert "sync" in str(exc)
        else:  # pragma: no cover
            raise AssertionError("expected PermissionError")
    finally:
        reset_scopes(token)
    admin_token = set_scopes(["admin"])
    try:
        require_scope("feeds")
    finally:
        reset_scopes(admin_token)


def test_api_key_lifecycle(tmp_path):
    store = Store(tmp_path / "keys.db")
    created = store.create_api_key("test", ["read", "sync"])
    assert created["key"].startswith("obs_key_")
    assert created["scopes"] == ["read", "sync"]
    row = store.verify_api_key(created["key"])
    assert row["id"] == created["id"]
    assert row["scopes"] == ["read", "sync"]
    assert store.verify_api_key("bogus") is None
    assert store.verify_api_key("") is None
    listed = store.list_api_keys()
    assert listed[0]["id"] == created["id"]
    assert store.revoke_api_key(created["id"]) is True
    assert store.verify_api_key(created["key"]) is None
    assert store.list_api_keys()[0]["revoked_at"] is not None
    assert store.revoke_api_key(created["id"]) is False
