"""Runtime configuration from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, "1" if default else "0").strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    database_path: Path
    public_base_url: str
    admin_password: str = ""
    secret_key: str = ""
    scheduler_enabled: bool = False
    sync_interval_minutes: int = 60
    feed_interval_seconds: int = 300
    plaid_client_id: str = ""
    plaid_secret: str = ""
    plaid_env: str = "sandbox"
    mx_client_id: str = ""
    mx_api_key: str = ""
    mx_env: str = "development"
    mx_api_version: str = "v20260929"
    mx_user_id: str = "openbanksync"

    @property
    def ui_locked(self) -> bool:
        """True when the admin UI requires a password."""
        return bool(self.admin_password)

    @classmethod
    def from_env(cls) -> "Settings":
        db = os.environ.get(
            "OPENBANKSYNC_DB",
            str(Path.home() / ".local" / "share" / "openbanksync" / "openbanksync.db"),
        )
        base = os.environ.get("OPENBANKSYNC_PUBLIC_URL", "http://127.0.0.1:8787").rstrip("/")
        interval = os.environ.get("OPENBANKSYNC_SYNC_MINUTES", "60")
        feed_interval = os.environ.get("OPENBANKSYNC_FEED_INTERVAL_SECONDS", "300")
        return cls(
            database_path=Path(db).expanduser(),
            public_base_url=base,
            admin_password=os.environ.get("OPENBANKSYNC_ADMIN_PASSWORD", ""),
            secret_key=os.environ.get("OPENBANKSYNC_SECRET", ""),
            scheduler_enabled=_bool("OPENBANKSYNC_SCHEDULER"),
            sync_interval_minutes=_int(interval, 60),
            feed_interval_seconds=_int(feed_interval, 300),
            plaid_client_id=os.environ.get("PLAID_CLIENT_ID", ""),
            plaid_secret=os.environ.get("PLAID_SECRET", ""),
            plaid_env=os.environ.get("PLAID_ENV", "sandbox"),
            mx_client_id=os.environ.get("MX_CLIENT_ID", ""),
            mx_api_key=os.environ.get("MX_API_KEY", ""),
            mx_env=os.environ.get("MX_ENV", "development"),
            mx_api_version=os.environ.get("MX_API_VERSION", "v20260929"),
            mx_user_id=os.environ.get("MX_USER_ID", "openbanksync"),
        )


def _int(value: str, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
