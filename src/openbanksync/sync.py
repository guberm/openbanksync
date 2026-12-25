"""Provider registry, sync runner with run history, enrichments and webhooks."""

from __future__ import annotations

from typing import Any

import httpx

from .enrich import run_enrichments
from .providers import FileProvider, MxProvider, PlaidProvider, Provider, SimpleFinProvider
from .store import Store
from .webhooks import deliver_event

PROVIDERS: dict[str, type[Provider]] = {
    "file": FileProvider,
    "plaid": PlaidProvider,
    "mx": MxProvider,
    "simplefin": SimpleFinProvider,
}

AUTO_PROVIDERS = ("plaid", "mx", "simplefin")


def get_provider(name: str, **kwargs: Any) -> Provider:
    cls = PROVIDERS.get(name)
    if cls is None:
        raise KeyError(f"unknown provider: {name} (available: {', '.join(PROVIDERS)})")
    return cls(**kwargs)  # type: ignore[call-arg]


def sync_provider(store: Store, name: str = "file", **kwargs: Any) -> dict[str, Any]:
    """Low-level sync: run one provider and upsert its snapshot."""
    return get_provider(name, **kwargs).sync(store)


def provider_configured(store: Store, name: str) -> bool:
    """Whether a provider has something to sync."""
    if name == "plaid":
        return bool(store.list_plaid_items())
    if name == "mx":
        return bool(store.get_setting("mx_user_guid"))
    if name == "simplefin":
        return bool(store.list_simplefin_sources())
    if name == "file":
        return True
    return False


def sync_and_record(
    store: Store,
    name: str,
    transport: httpx.BaseTransport | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Sync one provider, record the run, re-enrich and fire sync.completed webhooks."""
    run_id = store.start_sync_run(name)
    try:
        if transport is not None and name in ("plaid", "mx", "simplefin"):
            kwargs.setdefault("transport", transport)
        counts = get_provider(name, **kwargs).sync(store)
    except Exception as exc:
        store.finish_sync_run(run_id, "error", error=str(exc))
        deliver_event(
            store,
            "sync.failed",
            {"provider": name, "run_id": run_id, "error": str(exc)},
            transport=transport,
        )
        raise
    status = "partial" if counts.get("errors") else "ok"
    store.finish_sync_run(run_id, status, counts)
    enrich_counts: dict[str, int] = {}
    if counts.get("accounts") or counts.get("transactions"):
        enrich_counts = run_enrichments(store)
    hooks = deliver_event(
        store,
        "sync.completed",
        {"provider": name, "run_id": run_id, "counts": counts, "enrichments": enrich_counts},
        transport=transport,
    )
    return {
        "provider": name,
        "run_id": run_id,
        "status": status,
        "synced": counts,
        "enrichments": enrich_counts,
        "webhooks": hooks,
    }


def sync_all(store: Store, transport: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """Sync every configured automatic provider; failures do not stop the others."""
    results: dict[str, Any] = {}
    for name in AUTO_PROVIDERS:
        if not provider_configured(store, name):
            continue
        try:
            results[name] = sync_and_record(store, name, transport=transport)
        except Exception as exc:  # noqa: BLE001 - reported per provider
            results[name] = {"provider": name, "status": "error", "error": str(exc)}
    return results
