"""API-key scopes, request context and admin UI session signing."""

from __future__ import annotations

import base64
import contextvars
import hashlib
import hmac
import time

from .config import Settings
from .store import ALL_SCOPES

_scope_var: contextvars.ContextVar[frozenset[str] | None] = contextvars.ContextVar("obs_scopes", default=None)


def set_scopes(scopes: list[str] | None) -> contextvars.Token:
    """Attach the calling API key's scopes to the current task; None means local/full access."""
    return _scope_var.set(frozenset(scopes) if scopes is not None else None)


def reset_scopes(token: contextvars.Token) -> None:
    _scope_var.reset(token)


def current_scopes() -> set[str]:
    value = _scope_var.get()
    return set(ALL_SCOPES) if value is None else set(value)


def require_scope(scope: str) -> None:
    """Raise PermissionError when a remote API key does not carry the required scope.

    Stdio/local calls (no key attached) always pass.
    """
    value = _scope_var.get()
    if value is None:
        return
    if scope not in value and "admin" not in value:
        raise PermissionError(f"API key lacks required scope: {scope}")


def _signing_key(settings: Settings) -> bytes:
    secret = settings.secret_key or f"openbanksync:{settings.admin_password}"
    return hashlib.sha256(secret.encode()).digest()


def make_session(settings: Settings, ttl: int = 7 * 24 * 3600) -> str:
    issued = str(int(time.time()))
    expires = str(int(time.time()) + ttl)
    payload = f"{issued}.{expires}"
    sig = hmac.new(_signing_key(settings), payload.encode(), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}.{sig}".encode()).decode()


def verify_session(settings: Settings, cookie: str | None) -> bool:
    if not settings.ui_locked:
        return True
    if not cookie:
        return False
    try:
        raw = base64.urlsafe_b64decode(cookie.encode()).decode()
        issued, expires, sig = raw.split(".")
        expected = hmac.new(_signing_key(settings), f"{issued}.{expires}".encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected) and int(expires) > int(time.time())
    except (ValueError, UnicodeDecodeError):
        return False


def check_password(settings: Settings, supplied: str) -> bool:
    if not settings.ui_locked:
        return True
    return hmac.compare_digest(settings.admin_password, supplied or "")
