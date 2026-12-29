"""Tests for checking a user's own key before it's stored.

Pinned here, with the answers that OpenCode was seen to give:

* An empty chat request to each plan says 401 (bad key), 403 (no such plan on
  this account), 402 (no balance) or 400 (fine, just empty), spending nothing.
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
)

GO_CHAT = f"{OPENCODE_BASE_URL}/chat/completions"
ZEN_CHAT = f"{OPENCODE_ZEN_BASE_URL}/chat/completions"
EMPTY = httpx.Response(400, json={"error": {"type": "invalid_request_error"}})
NO_PLAN = httpx.Response(403, json={"error": {"message": "Model access is disabled"}})
NO_BALANCE = httpx.Response(402, json={"error": {"message": "Your balance is empty"}})
BAD_KEY = httpx.Response(401, json={"error": {"type": "AuthError"}})


async def _check(key: str = "sk-user"):
    async with httpx.AsyncClient() as client:
        return await check_key(key, client)


@pytest.mark.asyncio
class TestOpenCode:
    @pytest.mark.parametrize(
        "go, zen, plans",
        [
            (EMPTY, EMPTY, ["go", "zen"]),
            (EMPTY, NO_PLAN, ["go"]),
            (EMPTY, NO_BALANCE, ["go"]),
            (NO_PLAN, EMPTY, ["zen"]),
        ],
        ids=["both", "go-only", "go-without-balance", "zen-only"],
    )
    async def test_the_plans_a_key_reaches(self, go, zen, plans):
        with respx.mock:
            go_route = respx.post(GO_CHAT).mock(return_value=go)
            respx.post(ZEN_CHAT).mock(return_value=zen)
            status = await _check()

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
                await _check()

    async def test_a_bad_key_is_rejected_without_trying_zen(self):
        with respx.mock:
            respx.post(GO_CHAT).mock(return_value=BAD_KEY)
            zen = respx.post(ZEN_CHAT).mock(return_value=EMPTY)
            with pytest.raises(KeyRejected, match="didn't accept this key"):
                await _check()

        assert not zen.called

    async def test_an_unreachable_provider_is_try_again(self):
        with respx.mock:
            respx.post(GO_CHAT).mock(return_value=httpx.Response(500))
            with pytest.raises(KeyCheckUnavailable):
                await _check()
