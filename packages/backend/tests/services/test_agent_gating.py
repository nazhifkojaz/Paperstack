"""Tests for which picks get the agent loop.

The loop sends tools, so it runs only where someone vouches for them: the
catalog for our models, OpenRouter's own list for a user's OpenRouter model,
and our smoke-verified upstreams for a user's OpenCode model.
"""

import pytest

from app.core.config import settings
from app.services.chat_orchestrator import ChatOrchestrator


@pytest.fixture(autouse=True)
def _agent_on(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_CHAT_ENABLED", True)


@pytest.fixture
def openrouter_says(monkeypatch):
    flags: dict[str, bool | None] = {}

    async def fake_tools_flag(listing, model_id, client):
        assert listing == "openrouter"
        return flags.get(model_id)

    monkeypatch.setattr("app.services.chat_orchestrator.tools_flag", fake_tools_flag)
    return flags


async def _enabled(provider, model, client=object()):
    return await ChatOrchestrator.agent_mode_enabled(
        provider=provider, model=model, http_client=client
    )


@pytest.mark.asyncio
async def test_our_models_follow_the_catalog():
    # The built-in catalog: every Paper* model smoke-verified with tools.
    assert await _enabled("opencode", "paper-fast") is True
    assert await _enabled("opencode", None) is True  # the default
    assert await _enabled("opencode", "not-in-catalog") is False


@pytest.mark.asyncio
async def test_an_openrouter_model_follows_openrouters_list(openrouter_says):
    openrouter_says.update({"a/tools": True, "b/none": False})

    assert await _enabled("openrouter", "a/tools") is True
    assert await _enabled("openrouter", "b/none") is False
    # Not listed: nobody vouches.
    assert await _enabled("openrouter", "c/unknown") is False
    # No client to ask with: no agent loop, rather than a guess.
    assert await _enabled("openrouter", "a/tools", client=None) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["opencode-go", "opencode-zen"])
async def test_an_opencode_model_borrows_our_smoke_verdict(provider):
    # paper-balanced is served by deepseek-v4-pro with tools on.
    assert await _enabled(provider, "deepseek-v4-pro") is True
    assert await _enabled(provider, "kimi-k3") is False


@pytest.mark.asyncio
async def test_the_kill_switch_wins(monkeypatch, openrouter_says):
    monkeypatch.setattr(settings, "AGENT_CHAT_ENABLED", False)
    openrouter_says["a/tools"] = True

    assert await _enabled("opencode", "paper-fast") is False
    assert await _enabled("openrouter", "a/tools") is False
