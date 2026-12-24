"""Provider and import tests."""

from __future__ import annotations

import pytest

from openbanksync.providers import FileProvider, PlaidProvider, ProviderError
from openbanksync.store import Store

from .conftest import SEED


def test_file_provider_import(tmp_path):
    store = Store(tmp_path / "import.db")
    counts = FileProvider(SEED).sync(store)
    assert counts == {"connections": 1, "accounts": 2, "transactions": 4}
    assert len(store.list_accounts()) == 2
    assert len(store.list_connections()) == 1
    tx = store.list_transactions(["demo_chequing"], include_pending=False)
    assert len(tx) == 2


def test_import_is_idempotent(tmp_path):
    store = Store(tmp_path / "import.db")
    provider = FileProvider(SEED)
    provider.sync(store)
    provider.sync(store)
    assert len(store.list_accounts()) == 2
    assert len(store.list_transactions(["demo_chequing", "demo_visa"], include_pending=True)) == 4


def test_file_provider_missing_file(tmp_path):
    with pytest.raises(ProviderError):
        FileProvider(tmp_path / "missing.json").fetch()


def test_plaid_provider_is_stub(monkeypatch):
    monkeypatch.delenv("PLAID_CLIENT_ID", raising=False)
    monkeypatch.delenv("PLAID_SECRET", raising=False)
    with pytest.raises(ProviderError, match="not configured"):
        PlaidProvider().fetch()
    monkeypatch.setenv("PLAID_CLIENT_ID", "cid")
    monkeypatch.setenv("PLAID_SECRET", "sec")
    with pytest.raises(ProviderError, match="roadmap placeholder"):
        PlaidProvider().fetch()
