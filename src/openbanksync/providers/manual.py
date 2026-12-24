"""File provider: imports a SimpleFIN-shaped JSON export from disk.

This is the skeleton ingestion path: export or seed a JSON Account Set and run
``openbanksync import <file>`` (or ``openbanksync sync --provider file``).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .base import Provider, ProviderError


class FileProvider(Provider):
    name = "file"

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path or os.environ.get("OPENBANKSYNC_IMPORT_FILE", "") or "")

    def fetch(self, store: Any = None) -> dict[str, Any]:
        if not self.path or not self.path.exists():
            raise ProviderError(
                "File provider needs a JSON snapshot: pass a path or set OPENBANKSYNC_IMPORT_FILE"
            )
        payload = json.loads(self.path.read_text())
        if not isinstance(payload, dict) or "accounts" not in payload:
            raise ProviderError("Snapshot must be a JSON object with an 'accounts' array")
        return payload
