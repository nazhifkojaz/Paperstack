"""Tests for the provider model listings behind the console's pickers.

Pinned here: each provider's list is parsed into ids (and Claude's display
names), a missing key or a provider error becomes a readable ``error`` rather
than an exception, the cache spares the provider repeat calls, and a failed
refresh serves the last good list instead of an empty one.
"""

from types import SimpleNamespace

import anthropic
import httpx
import httpx2
import pytest
import respx

from app.core.config import settings
from app.services import upstream_models_service as svc
from app.services.llm_service import (
    OPENCODE_BASE_URL,
    OPENCODE_ZEN_BASE_URL,
    OPENROUTER_BASE_URL,
)

OPENCODE_MODELS = f"{OPENCODE_BASE_URL}/models"
OPENCODE_ZEN_MODELS = f"{OPENCODE_ZEN_BASE_URL}/models"
OPENROUTER_MODELS = f"{OPENROUTER_BASE_URL}/models"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


class StubModels:
    """``client.models.list()`` as the SDK shapes it: an async iterator."""

    def __init__(self, items=None, error=None) -> None:
        self.items = items or []
        self.error = error
        self.calls = 0

    def list(self, **_kwargs):
        self.calls += 1
        items, error = self.items, self.error

        async def iterate():
            if error is not None:
                raise error
            for item in items:
                yield item

        return iterate()


@pytest.fixture(autouse=True)
def _fresh_cache():
    svc.reset_cache()
    yield
    svc.reset_cache()


@pytest.fixture
def opencode_key(monkeypatch):
    monkeypatch.setattr(settings, "OPENCODE_API_KEY", "oc-test-key")


def _claude(models: StubModels, monkeypatch) -> None:
    monkeypatch.setattr(
        svc, "get_anthropic_client", lambda: SimpleNamespace(models=models)
    )


@pytest.mark.asyncio
class TestOpenCode:
    async def test_lists_ids_without_a_key(self, monkeypatch):
        # Public: the list is the same for everybody, so no key is sent, and a
        # server without OPENCODE_API_KEY can still offer users the list.
        monkeypatch.setattr(settings, "OPENCODE_API_KEY", None)
        with respx.mock:
            route = respx.get(OPENCODE_MODELS).mock(
                return_value=httpx.Response(
                    200,
                    json={"data": [{"id": "deepseek-v4-flash"}, {"id": "glm-5.3"}, {}]},
                )
            )
            async with httpx.AsyncClient() as client:
                listing = await svc.list_upstream_models("opencode", client)

        assert [m.id for m in listing.models] == ["deepseek-v4-flash", "glm-5.3"]
        assert listing.error is None
        assert "Authorization" not in route.calls.last.request.headers
        # OpenCode says nothing about tools.
        assert all(m.tools is None for m in listing.models)

    async def test_zen_has_its_own_list(self):
        with respx.mock:
            respx.get(OPENCODE_ZEN_MODELS).mock(
                return_value=httpx.Response(
                    200, json={"data": [{"id": "big-pickle"}, {"id": "glm-5.3"}]}
                )
            )
            async with httpx.AsyncClient() as client:
                listing = await svc.list_upstream_models("opencode-zen", client)

        assert [m.id for m in listing.models] == ["big-pickle", "glm-5.3"]

    @pytest.mark.parametrize(
        "response, error",
        [
            (httpx.Response(503), "OpenCode returned HTTP 503."),
            (
                httpx.Response(200, text="<html>"),
                "OpenCode returned a list this app can't read.",
            ),
            (
                httpx.Response(200, json={"data": "nope"}),
                "OpenCode returned a list this app can't read.",
            ),
        ],
    )
    async def test_a_bad_answer_is_an_error(self, opencode_key, response, error):
        with respx.mock:
            respx.get(OPENCODE_MODELS).mock(return_value=response)
            async with httpx.AsyncClient() as client:
                listing = await svc.list_upstream_models("opencode", client)

        assert listing.models == []
        assert listing.error == error

    async def test_no_answer_is_an_error(self, opencode_key):
        with respx.mock:
            respx.get(OPENCODE_MODELS).mock(side_effect=httpx.ConnectTimeout("slow"))
            async with httpx.AsyncClient() as client:
                listing = await svc.list_upstream_models("opencode", client)

        assert listing.error == "OpenCode didn't answer (ConnectTimeout)."


@pytest.mark.asyncio
class TestClaude:
    async def test_lists_ids_names_and_retirements(self, monkeypatch):
        _claude(
            StubModels(
                [
                    SimpleNamespace(
                        id="claude-haiku-5-5",
                        display_name="Claude Haiku 5.5",
                        lifecycle="active",
                        deprecated_at=None,
                    ),
                    SimpleNamespace(
                        id="claude-opus-4-5-20251101",
                        display_name="Claude Opus 4.5",
                        lifecycle="deprecated",
                        deprecated_at=None,
                    ),
                    # An older SDK shape without lifecycle, retirement announced.
                    SimpleNamespace(
                        id="claude-sonnet-4-5-20250929",
                        display_name="Claude Sonnet 4.5",
                        deprecated_at="2026-09-01T00:00:00Z",
                    ),
                ]
            ),
            monkeypatch,
        )
        async with httpx.AsyncClient() as client:
            listing = await svc.list_upstream_models("anthropic", client)

        assert [(m.id, m.name, m.deprecated) for m in listing.models] == [
            ("claude-haiku-5-5", "Claude Haiku 5.5", False),
            ("claude-opus-4-5-20251101", "Claude Opus 4.5", True),
            ("claude-sonnet-4-5-20250929", "Claude Sonnet 4.5", True),
        ]

    async def test_missing_key_is_an_error(self, monkeypatch):
        monkeypatch.setattr(svc, "get_anthropic_client", lambda: None)
        async with httpx.AsyncClient() as client:
            listing = await svc.list_upstream_models("anthropic", client)

        assert listing.error == "ANTHROPIC_API_KEY isn't set on the server."

    async def test_an_api_error_is_an_error(self, monkeypatch):
        request = httpx2.Request("GET", "https://api.anthropic.com/v1/models")
        _claude(
            StubModels(
                error=anthropic.APIStatusError(
                    "unauthorized",
                    response=httpx2.Response(401, request=request),
                    body=None,
                )
            ),
            monkeypatch,
        )
        async with httpx.AsyncClient() as client:
            listing = await svc.list_upstream_models("anthropic", client)

        assert listing.error == "Claude's API returned HTTP 401."


@pytest.mark.asyncio
class TestOpenRouter:
    async def test_lists_ids_and_names_without_our_key(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "or-test-key")
        with respx.mock:
            route = respx.get(OPENROUTER_MODELS).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "id": "openai/gpt-5.5",
                                "name": "OpenAI: GPT-5.5",
                                "supported_parameters": ["tools", "temperature"],
                            },
                            {
                                "id": "old/model",
                                "name": "Old: Model",
                                "expiration_date": "2026-11-01",
                                "supported_parameters": ["temperature"],
                            },
                        ]
                    },
                )
            )
            async with httpx.AsyncClient() as client:
                listing = await svc.list_upstream_models("openrouter", client)

        assert [(m.id, m.name, m.deprecated, m.tools) for m in listing.models] == [
            ("openai/gpt-5.5", "OpenAI: GPT-5.5", False, True),
            ("old/model", "Old: Model", True, False),
        ]
        assert "Authorization" not in route.calls.last.request.headers

    async def test_tools_flag_reads_one_model(self):
        with respx.mock:
            respx.get(OPENROUTER_MODELS).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "data": [
                            {"id": "a/tools", "supported_parameters": ["tools"]},
                            {"id": "b/none", "supported_parameters": []},
                        ]
                    },
                )
            )
            async with httpx.AsyncClient() as client:
                assert await svc.tools_flag("openrouter", "a/tools", client) is True
                assert await svc.tools_flag("openrouter", "b/none", client) is False
                # Not listed: nobody vouches either way.
                assert await svc.tools_flag("openrouter", "c/unknown", client) is None


@pytest.mark.asyncio
class TestCache:
    async def test_a_fresh_list_is_served_from_cache(self, opencode_key):
        clock = FakeClock()
        with respx.mock:
            route = respx.get(OPENCODE_MODELS).mock(
                return_value=httpx.Response(200, json={"data": [{"id": "glm-5.3"}]})
            )
            async with httpx.AsyncClient() as client:
                await svc.list_upstream_models("opencode", client, clock=clock)
                clock.now += svc.CACHE_TTL_SECONDS - 1
                await svc.list_upstream_models("opencode", client, clock=clock)
                assert route.call_count == 1

                clock.now += 2
                await svc.list_upstream_models("opencode", client, clock=clock)
                assert route.call_count == 2

    async def test_providers_are_cached_separately(self, opencode_key, monkeypatch):
        models = StubModels(
            [SimpleNamespace(id="claude-haiku-5-5", display_name="Haiku")]
        )
        _claude(models, monkeypatch)
        with respx.mock:
            respx.get(OPENCODE_MODELS).mock(
                return_value=httpx.Response(200, json={"data": [{"id": "glm-5.3"}]})
            )
            async with httpx.AsyncClient() as client:
                opencode = await svc.list_upstream_models("opencode", client)
                claude = await svc.list_upstream_models("anthropic", client)

        assert [m.id for m in opencode.models] == ["glm-5.3"]
        assert [m.id for m in claude.models] == ["claude-haiku-5-5"]
        assert models.calls == 1

    async def test_a_failed_refresh_serves_the_last_good_list(self, opencode_key):
        clock = FakeClock()
        with respx.mock:
            route = respx.get(OPENCODE_MODELS).mock(
                return_value=httpx.Response(200, json={"data": [{"id": "glm-5.3"}]})
            )
            async with httpx.AsyncClient() as client:
                await svc.list_upstream_models("opencode", client, clock=clock)
                route.mock(return_value=httpx.Response(502))
                clock.now += svc.CACHE_TTL_SECONDS + 1
                listing = await svc.list_upstream_models(
                    "opencode", client, clock=clock
                )

        assert [m.id for m in listing.models] == ["glm-5.3"]
        assert listing.error is None

    async def test_an_error_is_not_cached(self, opencode_key):
        with respx.mock:
            route = respx.get(OPENCODE_MODELS).mock(return_value=httpx.Response(502))
            async with httpx.AsyncClient() as client:
                first = await svc.list_upstream_models("opencode", client)
                route.mock(
                    return_value=httpx.Response(200, json={"data": [{"id": "glm-5.3"}]})
                )
                second = await svc.list_upstream_models("opencode", client)

        assert first.error == "OpenCode returned HTTP 502."
        assert [m.id for m in second.models] == ["glm-5.3"]
