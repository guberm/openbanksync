"""Plaid provider (roadmap placeholder).

OpenBankSync will use Plaid as the bank connectivity layer for US and Canadian
institutions, mirroring how BankSync itself connects in Canada. This module is
intentionally unimplemented in the 0.1 skeleton; the interface is frozen so the
SimpleFIN API, MCP tools and Sure sync do not need to change when it lands.
"""

from __future__ import annotations

import os
from typing import Any

from .base import Provider, ProviderError


class PlaidProvider(Provider):
    name = "plaid"

    def __init__(self) -> None:
        self.client_id = os.environ.get("PLAID_CLIENT_ID", "")
        self.secret = os.environ.get("PLAID_SECRET", "")
        self.env = os.environ.get("PLAID_ENV", "sandbox")

    def fetch(self) -> dict[str, Any]:
        missing = [k for k, v in {"PLAID_CLIENT_ID": self.client_id, "PLAID_SECRET": self.secret}.items() if not v]
        if missing:
            raise ProviderError(f"Plaid provider is not configured; missing: {', '.join(missing)}")
        raise ProviderError(
            "Plaid provider is a roadmap placeholder in 0.1: link flow, item storage and "
            "transactions/balance pulls land next. Use the file provider for now."
        )
