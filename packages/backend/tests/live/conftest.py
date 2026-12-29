"""Fixtures for the opt-in live e2e suite.

Shadows the parent conftest's autouse key-scrubbing (same fixture name wins
for tests under tests/live/): live tests need the real provider keys from
.env, and the skip gate. DB fixtures are inherited unchanged.
"""

import os

import pytest

from app.core.config import Settings, settings


def _live_settings() -> Settings:
    """A fresh Settings straight from .env / environment."""
    return Settings()


@pytest.fixture(autouse=True)
def set_test_env_vars(monkeypatch):
    """Parent fixture's guarantees, but with real provider keys restored."""
    monkeypatch.setenv("JWT_SECRET", "test_secret_for_jwt_signing")
    monkeypatch.setenv("ENCRYPTION_KEY", "test_encryption_key_32_bytes_long")
    monkeypatch.setenv("GITHUB_CLIENT_ID", "test_github_client_id")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "test_github_client_secret")
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:5173")

    live = _live_settings()
    monkeypatch.setattr(settings, "OPENCODE_API_KEY", live.OPENCODE_API_KEY)


@pytest.fixture(autouse=True)
def require_live_gate():
    if os.environ.get("PAPERSTACK_LIVE_E2E") != "1":
        pytest.skip("PAPERSTACK_LIVE_E2E=1 required for live e2e")


@pytest.fixture
def live_model() -> str:
    return os.environ.get("PAPERSTACK_LIVE_MODEL", "deepseek-v4.1-flash")


@pytest.fixture
def live_api_key() -> str:
    if not settings.OPENCODE_API_KEY:
        pytest.skip("no OPENCODE_API_KEY")
    return settings.OPENCODE_API_KEY
