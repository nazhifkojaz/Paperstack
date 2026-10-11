"""Tests for checking a user's own key before it's stored.

Pinned here, with each provider's observed answers:

* OpenRouter: ``GET /key`` says 401 for a bad key and reports credit and tier
  for a good one.
* OpenCode: an empty chat request to each plan says 401 (bad key), 403 (no
  such plan on this account) or 400 (fine, just empty), spending nothing.
* A key that reaches no plan is refused with the reason; a provider that
  can't be asked is "try again", never "bad key".
"""

import json

import httpx
import pytest
import respx

from app.services.key_check_service import (
    KeyCheckUnavailable,
    KeyRejected,
    check_key,
)
from app.services.llm_service import (
    OPENCODE_BASE_URL,
    OPENCODE_SESSION_HEADER,
    OPENCODE_ZEN_BASE_URL,
    OPENROUTER_BASE_URL,
)

OPENROUTER_KEY = f"{OPENROUTER_BASE_URL}/key"
GO_CHAT = f"{OPENCODE_BASE_URL}/chat/completions"
ZEN_CHAT = f"{OPENCODE_ZEN_BASE_URL}/chat/completions"
EMPTY = httpx.Response(400, json={"error": {"type": "invalid_request_error"}})
NO_PLAN = httpx.Response(403, json={"error": {"message": "Model access is disabled"}})
BAD_KEY = httpx.Response(401, json={"error": {"type": "AuthError"}})


async def _check(provider: str, key: str = "sk-user"):
    async with httpx.AsyncClient() as client:
        return await check_key(provider, key, client)


@pytest.mark.asyncio
class TestOpenRouter:
    async def test_a_good_key_reports_its_credit(self):
        with respx.mock:
            route = respx.get(OPENROUTER_KEY).mock(
                return_value=httpx.Response(
                    200,
                    json={"data": {"is_free_tier": False, "limit_remaining": 4.2}},
                )
            )
            status = await _check("openrouter")

        assert status.is_free_tier is False
        assert status.limit_remaining == 4.2
        assert status.plans == []
        assert route.calls.last.request.headers["Authorization"] == "Bearer sk-user"

    async def test_no_limit_is_none_not_zero(self):
        with respx.mock:
            respx.get(OPENROUTER_KEY).mock(
                return_value=httpx.Response(
                    200, json={"data": {"is_free_tier": True, "limit_remaining": None}}
                )
            )
            status = await _check("openrouter")

        assert status.is_free_tier is True
        assert status.limit_remaining is None

    async def test_a_bad_key_is_rejected(self):
        with respx.mock:
            respx.get(OPENROUTER_KEY).mock(return_value=httpx.Response(401))
            with pytest.raises(KeyRejected, match="didn't accept this key"):
                await _check("openrouter")

    @pytest.mark.parametrize(
        "answer",
        [httpx.Response(502), httpx.ConnectTimeout("slow")],
        ids=["5xx", "timeout"],
    )
    async def test_an_unreachable_provider_is_try_again(self, answer):
        with respx.mock:
            route = respx.get(OPENROUTER_KEY)
            if isinstance(answer, Exception):
                route.mock(side_effect=answer)
            else:
                route.mock(return_value=answer)
            with pytest.raises(KeyCheckUnavailable, match="Try again"):
                await _check("openrouter")


@pytest.mark.asyncio
class TestOpenCode:
    @pytest.mark.parametrize(
        "go, zen, plans",
        [
            (EMPTY, EMPTY, ["go", "zen"]),
            (EMPTY, NO_PLAN, ["go"]),
            (NO_PLAN, EMPTY, ["zen"]),
        ],
        ids=["both", "go-only", "zen-only"],
    )
    async def test_the_plans_a_key_reaches(self, go, zen, plans):
        with respx.mock:
            go_route = respx.post(GO_CHAT).mock(return_value=go)
            respx.post(ZEN_CHAT).mock(return_value=zen)
            status = await _check("opencode")

        assert status.plans == plans
        sent = go_route.calls.last.request
        assert sent.headers["Authorization"] == "Bearer sk-user"
        assert sent.headers[OPENCODE_SESSION_HEADER]
        # Nothing to answer, so nothing billed.
        assert json.loads(sent.content)["messages"] == []

    async def test_a_key_with_no_plan_is_refused_with_the_reason(self):
        with respx.mock:
            respx.post(GO_CHAT).mock(return_value=NO_PLAN)
            respx.post(ZEN_CHAT).mock(return_value=NO_PLAN)
            with pytest.raises(KeyRejected, match="no Go plan or Zen balance"):
                await _check("opencode")

    async def test_a_bad_key_is_rejected_without_trying_zen(self):
        with respx.mock:
            respx.post(GO_CHAT).mock(return_value=BAD_KEY)
            zen = respx.post(ZEN_CHAT).mock(return_value=EMPTY)
            with pytest.raises(KeyRejected, match="didn't accept this key"):
                await _check("opencode")

        assert not zen.called

    async def test_an_unreachable_provider_is_try_again(self):
        with respx.mock:
            respx.post(GO_CHAT).mock(return_value=httpx.Response(500))
            with pytest.raises(KeyCheckUnavailable):
                await _check("opencode")
