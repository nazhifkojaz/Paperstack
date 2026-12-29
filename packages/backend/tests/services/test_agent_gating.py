"""Tests for which picks get the agent loop.

The loop sends tools, so it runs only where someone vouches for them: the
catalog for our models, and our smoke-verified upstreams for a user's own.
"""

import pytest

from app.core.config import settings
from app.services.chat_orchestrator import ChatOrchestrator


@pytest.fixture(autouse=True)
def _agent_on(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_CHAT_ENABLED", True)


async def _enabled(provider, model):
    return await ChatOrchestrator.agent_mode_enabled(provider=provider, model=model)


@pytest.mark.asyncio
async def test_our_models_follow_the_catalog():
    # The built-in catalog: every Paper* model smoke-verified with tools.
    assert await _enabled("opencode", "paper-fast") is True
    assert await _enabled("opencode", None) is True  # the default
    assert await _enabled("opencode", "not-in-catalog") is False


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["opencode-go", "opencode-zen"])
async def test_an_opencode_model_borrows_our_smoke_verdict(provider):
    # paper-balanced is served by deepseek-v4-pro with tools on.
    assert await _enabled(provider, "deepseek-v4-pro") is True
    assert await _enabled(provider, "kimi-k3") is False


@pytest.mark.asyncio
async def test_the_kill_switch_wins(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_CHAT_ENABLED", False)

    assert await _enabled("opencode", "paper-fast") is False
    assert await _enabled("opencode-go", "deepseek-v4-pro") is False
