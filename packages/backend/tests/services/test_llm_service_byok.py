"""Tests for calls on a user's own OpenCode key, and for OpenCode's model errors.

Pinned here:

* ``opencode-go`` / ``opencode-zen`` go to that plan's base URL with the
  user's key, the session header and the model as picked: no alias, no Claude
  hop, no fallback. Telemetry records which plan answered.
* ``ModelProtocolUnsupported`` becomes ModelUnsupportedError and is learned,
  for whichever key met it; a model that is gone becomes
  ModelUnavailableError. Other 400s stay plain request errors.
* On our key both are worth falling back from: another model would answer.
  On a user's key they reach the user.
* A streamed error is read before it is classified, so a 5xx stream still
  falls back and a refused stream is still recognised.
* A pick on a user's own key always names its model.
"""

import json

import httpx
import pytest
import respx

from app.core.config import settings
from app.services.exceptions import (
    LLMProviderError,
    ModelUnavailableError,
    ModelUnsupportedError,
)
from app.services.llm_service import (
    OPENCODE_BASE_URL,
    OPENCODE_SESSION_HEADER,
    OPENCODE_ZEN_BASE_URL,
    LLMService,
)
from app.services.model_formats import model_formats

GO_CHAT = f"{OPENCODE_BASE_URL}/chat/completions"
ZEN_CHAT = f"{OPENCODE_ZEN_BASE_URL}/chat/completions"


def _refuse_other_formats(base: str) -> None:
    """Inside respx.mock: the Messages and Responses probes refuse too."""
    for path in ("messages", "responses"):
        respx.post(f"{base}/{path}").mock(
            return_value=httpx.Response(400, json=PROTOCOL_UNSUPPORTED)
        )


PROTOCOL_UNSUPPORTED = {
    "type": "error",
    "error": {
        "type": "ModelProtocolUnsupported",
        "message": "Model does not support this protocol.",
    },
}
MODEL_UNAVAILABLE = {
    "error": {
        "type": "server_error",
        "message": "Upstream request failed: Model is unavailable.",
    }
}
NOT_IN_GO = {
    "error": {
        "type": "ModelError",
        "message": "Model deepseek-v4-flash isn't included in OpenCode Go",
    }
}


def _completion(text: str = "ok") -> dict:
    return {
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 1},
    }


def _sse(tokens: list[str]) -> httpx.Response:
    lines = [
        "data: " + json.dumps({"choices": [{"delta": {"content": t}}]}) for t in tokens
    ]
    return httpx.Response(
        200,
        text="\n\n".join([*lines, "data: [DONE]"]) + "\n\n",
        headers={"content-type": "text/event-stream"},
    )


@pytest.fixture(autouse=True)
def _forget_learned_models():
    model_formats.reset()
    yield
    model_formats.reset()


@pytest.mark.asyncio
class TestOwnOpenCodeKey:
    @pytest.mark.parametrize(
        "provider, url", [("opencode-go", GO_CHAT), ("opencode-zen", ZEN_CHAT)]
    )
    async def test_a_call_goes_to_that_plan_with_the_users_key(self, provider, url):
        with respx.mock:
            route = respx.post(url).mock(
                return_value=httpx.Response(200, json=_completion("hi"))
            )
            async with httpx.AsyncClient() as client:
                svc = LLMService(http_client=client)
                text = await svc.call_llm(
                    provider,
                    "sys",
                    "user",
                    "user-key",
                    model="kimi-k2.6",
                    session_id="conv-1",
                )

        assert text == "hi"
        sent = route.calls.last.request
        assert sent.headers["Authorization"] == "Bearer user-key"
        assert sent.headers[OPENCODE_SESSION_HEADER] == "conv-1"
        # The id as picked: never resolved through our catalog's aliases.
        assert json.loads(sent.content)["model"] == "kimi-k2.6"
        assert svc.last_provider == provider
        assert svc.last_model == "kimi-k2.6"
        assert svc.last_model_alias is None

    async def test_a_paperstack_alias_on_a_users_key_is_sent_as_is(self):
        # 'paper-fast' means something on our key only. On the user's key it is
        # just an id, and OpenCode answers for it.
        with respx.mock:
            route = respx.post(GO_CHAT).mock(
                return_value=httpx.Response(200, json=_completion())
            )
            async with httpx.AsyncClient() as client:
                await LLMService(http_client=client).call_llm(
                    "opencode-go", "sys", "user", "user-key", model="paper-fast"
                )

        assert json.loads(route.calls.last.request.content)["model"] == "paper-fast"

    async def test_a_failure_reaches_the_user_with_no_fallback(self):
        with respx.mock:
            route = respx.post(ZEN_CHAT).mock(return_value=httpx.Response(503))
            async with httpx.AsyncClient() as client:
                with pytest.raises(LLMProviderError) as exc:
                    await LLMService(http_client=client).call_llm(
                        "opencode-zen", "sys", "user", "user-key", model="glm-5.3"
                    )

        assert exc.value.provider == "opencode-zen"
        assert exc.value.status_code == 503
        assert route.call_count == 1

    async def test_a_tool_round_goes_to_that_plan(self):
        with respx.mock:
            route = respx.post(ZEN_CHAT).mock(
                return_value=httpx.Response(200, json=_completion("answer"))
            )
            async with httpx.AsyncClient() as client:
                svc = LLMService(http_client=client)
                result = await svc.call_llm_with_tools(
                    "opencode-zen",
                    system_prompt="sys",
                    messages=[{"role": "user", "content": "q"}],
                    tools=[],
                    api_key="user-key",
                    model="glm-5.3",
                    session_id="conv-2",
                )

        assert result.content == "answer"
        sent = route.calls.last.request
        assert sent.headers[OPENCODE_SESSION_HEADER] == "conv-2"
        assert svc.last_provider == "opencode-zen"

    async def test_a_stream_goes_to_that_plan(self):
        with respx.mock:
            respx.post(GO_CHAT).mock(return_value=_sse(["a", "b"]))
            async with httpx.AsyncClient() as client:
                svc = LLMService(http_client=client)
                tokens = [
                    t
                    async for t in svc.stream_llm(
                        "opencode-go", "sys", [], "user-key", model="glm-5.3"
                    )
                ]

        assert tokens == ["a", "b"]
        assert svc.last_provider == "opencode-go"

    @pytest.mark.parametrize("provider", ["opencode-go", "opencode-zen"])
    async def test_an_own_key_call_names_its_model(self, provider):
        svc = LLMService(http_client=httpx.AsyncClient())
        with pytest.raises(ValueError, match="name their model"):
            await svc.call_llm(provider, "sys", "user", "user-key", model=None)


@pytest.mark.asyncio
class TestOpenCodeModelErrors:
    async def test_refused_in_every_format_is_typed_and_learned(self):
        with respx.mock:
            respx.post(ZEN_CHAT).mock(
                return_value=httpx.Response(400, json=PROTOCOL_UNSUPPORTED)
            )
            _refuse_other_formats(OPENCODE_ZEN_BASE_URL)
            async with httpx.AsyncClient() as client:
                with pytest.raises(ModelUnsupportedError) as exc:
                    await LLMService(http_client=client).call_llm(
                        "opencode-zen", "sys", "user", "user-key", model="gpt-6-luna"
                    )

        assert exc.value.model == "gpt-6-luna"
        assert model_formats.is_unsupported("opencode-zen", "gpt-6-luna")
        # Learned for the plan it was met on only.
        assert not model_formats.is_unsupported("opencode-go", "gpt-6-luna")

    async def test_model_unavailable_is_typed_but_not_learned(self):
        # A retired model isn't a protocol fact to remember: it may come back,
        # and the admin console flags it from OpenCode's list anyway.
        with respx.mock:
            respx.post(GO_CHAT).mock(
                return_value=httpx.Response(400, json=MODEL_UNAVAILABLE)
            )
            async with httpx.AsyncClient() as client:
                with pytest.raises(ModelUnavailableError):
                    await LLMService(http_client=client).call_llm(
                        "opencode-go", "sys", "user", "user-key", model="ox-alpha-free"
                    )

        assert model_formats.all() == {}

    async def test_any_other_400_stays_a_request_error(self):
        with respx.mock:
            respx.post(GO_CHAT).mock(
                return_value=httpx.Response(
                    400, json={"error": {"type": "invalid_request_error"}}
                )
            )
            async with httpx.AsyncClient() as client:
                with pytest.raises(LLMProviderError) as exc:
                    await LLMService(http_client=client).call_llm(
                        "opencode-go", "sys", "user", "user-key", model="glm-5.3"
                    )

        assert type(exc.value) is LLMProviderError
        assert model_formats.all() == {}

    async def test_a_refused_stream_is_read_and_recognised(self):
        with respx.mock:
            respx.post(GO_CHAT).mock(
                return_value=httpx.Response(400, json=PROTOCOL_UNSUPPORTED)
            )
            _refuse_other_formats(OPENCODE_BASE_URL)
            async with httpx.AsyncClient() as client:
                svc = LLMService(http_client=client)
                with pytest.raises(ModelUnsupportedError):
                    async for _ in svc.stream_llm(
                        "opencode-go", "sys", [], "user-key", model="grok-4.7"
                    ):
                        pass

        assert model_formats.is_unsupported("opencode-go", "grok-4.7")


@pytest.mark.asyncio
class TestOurKeyFallsBackFromDeadModels:
    """The wave 1 gap: a Paper* model pointed at an id OpenCode can't serve."""

    @pytest.fixture(autouse=True)
    def _fallback(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "deepseek-v4-flash")

    @staticmethod
    def _primary_then_fallback(first: httpx.Response):
        calls = []

        def handler(request):
            model = json.loads(request.content)["model"]
            calls.append(model)
            if model == "deepseek-v4-flash":
                return httpx.Response(200, json=_completion("from fallback"))
            return first

        return handler, calls

    @pytest.mark.parametrize(
        "refusal",
        [PROTOCOL_UNSUPPORTED, MODEL_UNAVAILABLE, NOT_IN_GO],
        ids=["protocol", "gone", "left the plan"],
    )
    async def test_a_call_falls_back(self, refusal):
        handler, calls = self._primary_then_fallback(httpx.Response(400, json=refusal))
        with respx.mock:
            respx.post(GO_CHAT).mock(side_effect=handler)
            # A protocol refusal is probed first; refused everywhere, it falls back.
            _refuse_other_formats(OPENCODE_BASE_URL)
            async with httpx.AsyncClient() as client:
                text = await LLMService(http_client=client).call_llm(
                    "opencode", "sys", "user", "our-key", model="claude-haiku-5-5"
                )

        assert text == "from fallback"
        assert calls == ["claude-haiku-5-5", "deepseek-v4-flash"]

    async def test_our_key_teaches_the_users_go_plan(self):
        # Our key is on Go, so what it learns holds for users' Go keys.
        handler, _ = self._primary_then_fallback(
            httpx.Response(400, json=PROTOCOL_UNSUPPORTED)
        )
        with respx.mock:
            respx.post(GO_CHAT).mock(side_effect=handler)
            _refuse_other_formats(OPENCODE_BASE_URL)
            async with httpx.AsyncClient() as client:
                await LLMService(http_client=client).call_llm(
                    "opencode", "sys", "user", "our-key", model="gpt-6-luna"
                )

        assert model_formats.is_unsupported("opencode-go", "gpt-6-luna")

    async def test_a_stream_that_5xxes_before_its_first_token_falls_back(self):
        handler, calls = self._primary_then_fallback(
            httpx.Response(502, text="bad gateway")
        )

        def streaming(request):
            response = handler(request)
            if response.status_code == 200:
                return _sse(["from ", "fallback"])
            return response

        with respx.mock:
            respx.post(GO_CHAT).mock(side_effect=streaming)
            async with httpx.AsyncClient() as client:
                tokens = [
                    t
                    async for t in LLMService(http_client=client).stream_llm(
                        "opencode", "sys", [], "our-key", model="glm-5.3"
                    )
                ]

        assert tokens == ["from ", "fallback"]
        assert calls == ["glm-5.3", "deepseek-v4-flash"]
