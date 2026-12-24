"""Runtime configuration from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    database_path: Path
    public_base_url: str

    @classmethod
    def from_env(cls) -> "Settings":
        db = os.environ.get("OPENBANKSYNC_DB", str(Path.home() / ".local" / "share" / "openbanksync" / "openbanksync.db"))
        base = os.environ.get("OPENBANKSYNC_PUBLIC_URL", "http://127.0.0.1:8787").rstrip("/")
        return cls(database_path=Path(db).expanduser(), public_base_url=base)
