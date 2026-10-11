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
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", live.OPENROUTER_API_KEY)
    monkeypatch.setattr(settings, "OPENCODE_API_KEY", live.OPENCODE_API_KEY)


@pytest.fixture(autouse=True)
def require_live_gate():
    if os.environ.get("PAPERSTACK_LIVE_E2E") != "1":
        pytest.skip("PAPERSTACK_LIVE_E2E=1 required for live e2e")


@pytest.fixture
def live_provider() -> str:
    import os

    return os.environ.get("PAPERSTACK_LIVE_PROVIDER", "opencode")


@pytest.fixture
def live_model(live_provider: str) -> str:
    import os

    defaults = {
        "opencode": "deepseek-v4.1-flash",
        "openrouter": "qwen/qwen3.7-plus",
    }
    return os.environ.get("PAPERSTACK_LIVE_MODEL", defaults[live_provider])


@pytest.fixture
def live_api_key(live_provider: str):
    if live_provider == "opencode":
        key = settings.OPENCODE_API_KEY
    else:
        key = settings.OPENROUTER_API_KEY
    if not key:
        pytest.skip(f"no API key for live provider {live_provider}")
    return key
