"""Shared pytest fixtures."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from openbanksync.app import create_app
from openbanksync.config import Settings

SEED = Path(__file__).resolve().parent.parent / "examples" / "seed.json"


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(database_path=tmp_path / "test.db", public_base_url="http://127.0.0.1:8787")


@pytest.fixture()
def app(settings: Settings):
    application = create_app(settings)
    application.state.store.upsert_snapshot(__import__("json").loads(SEED.read_text()))
    yield application
    application.state.store.close()


@pytest.fixture()
def client(app) -> TestClient:
    return TestClient(app)


def make_grant(app, scope=None):
    created = app.state.store.create_access("pytest", scope)
    claim_url = f"{app.state.settings.public_base_url}/simplefin/claim/{created['token']}"
    setup_token = base64.b64encode(claim_url.encode()).decode()
    return created, setup_token
