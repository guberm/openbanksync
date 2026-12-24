"""Provider interface: anything that can deliver a SimpleFIN-shaped Account Set."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..store import Store


class ProviderError(RuntimeError):
    """Raised when a provider cannot deliver data (not configured, auth, upstream)."""


class Provider(ABC):
    name: str = "base"

    @abstractmethod
    def fetch(self, store: Store | None = None) -> dict[str, Any]:
        """Return a SimpleFIN-shaped Account Set with connections and accounts."""

    def sync(self, store: Store) -> dict[str, Any]:
        payload = self.fetch(store)
        return store.upsert_snapshot(payload, provider=self.name)
