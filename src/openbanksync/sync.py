"""Provider registry and sync runner."""

from __future__ import annotations

from typing import Any

from .providers import FileProvider, PlaidProvider, Provider
from .store import Store

PROVIDERS: dict[str, type[Provider]] = {
    "file": FileProvider,
    "plaid": PlaidProvider,
}


def get_provider(name: str, **kwargs: Any) -> Provider:
    cls = PROVIDERS.get(name)
    if cls is None:
        raise KeyError(f"unknown provider: {name} (available: {', '.join(PROVIDERS)})")
    return cls(**kwargs)  # type: ignore[call-arg]


def sync_provider(store: Store, name: str = "file", **kwargs: Any) -> dict[str, int]:
    return get_provider(name, **kwargs).sync(store)
