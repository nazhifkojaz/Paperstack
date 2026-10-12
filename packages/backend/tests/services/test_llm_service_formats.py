"""Tests for speaking OpenCode in every wire format.

OpenCode serves each model in one native format (Chat Completions, Anthropic
Messages, OpenAI Responses) and translates only some into the others. Pinned
here, for every call shape (one-shot, stream, tool round) and key path (ours,
a user's Go key, a user's Zen key):

* a learned format is spoken directly, with that format's request shape;
* a refusal is detected for free and retried once in the right format, and
  remembered, so the next call goes straight there;
* refused everywhere, the error reaches the ladder (our key) or the user;
* usage is parsed in every format, so credits mean the same;
* a native turn only ever goes back to the model that produced it.

Messages goes through the ``anthropic`` SDK, which respx can't see (it runs on
httpx2), so those tests swap the OpenCode Messages client for a stub.
"""

import json
from types import SimpleNamespace

import anthropic
import httpx
import httpx2
import pytest
import respx

from app.core.config import settings
from app.services import llm_service as llm_module
from app.services.exceptions import LLMProviderError, ModelUnsupportedError
from app.services.llm_service import (
    OPENCODE_BASE_URL,
    OPENCODE_SESSION_HEADER,
    OPENCODE_ZEN_BASE_URL,
    LLMService,
    TokenUsage,
)
from app.services.model_formats import model_formats
from app.services.native_turns import NATIVE_KEY
from tests.services.test_llm_service_anthropic import (
    _SEARCH_TOOL,
    StubAnthropic,
    _message,
)

BASES = {
    "opencode": OPENCODE_BASE_URL,
    "opencode-go": OPENCODE_BASE_URL,
    "opencode-zen": OPENCODE_ZEN_BASE_URL,
}
KEY_PATHS = ["opencode", "opencode-go", "opencode-zen"]

REFUSED = {
    "type": "error",
    "error": {"type": "ModelProtocolUnsupported", "message": "no"},
}
INVALID = {"error": {"type": "invalid_request_error", "message": "empty input"}}


@pytest.fixture(autouse=True)
def _clean():
    model_formats.reset()
    yield
    model_formats.reset()


def _learn(provider: str, model: str, fmt: str) -> None:
    model_formats.record(provider, model, fmt)


def _response_body(text="hi", output=None, usage=None) -> dict:
    return {
        "id": "resp_1",
        "status": "completed",
        "error": None,
        "model": "grok-4.7",
        "output": output
        if output is not None
        else [
            {"type": "reasoning", "id": "rs_1", "summary": []},
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text}],
            },
        ],
        "usage": usage
        or {
            "input_tokens": 1251,
            "output_tokens": 64,
            "input_tokens_details": {"cached_tokens": 1152},
            "output_tokens_details": {"reasoning_tokens": 63},
        },
    }


def _sse(events: list[dict]) -> httpx.Response:
    text = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})


def _responses_stream(tokens: list[str]) -> httpx.Response:
    return _sse(
        [
            {"type": "response.created", "response": {"id": "resp_1"}},
            {"type": "response.reasoning_summary_text.delta", "delta": "thinking"},
            *({"type": "response.output_text.delta", "delta": t} for t in tokens),
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_1",
                    "model": "grok-4.7",
                    "usage": {
                        "input_tokens": 20,
                        "output_tokens": 7,
                        "input_tokens_details": {"cached_tokens": 0},
                    },
                },
            },
        ]
    )


def _chat_body(text="from chat") -> dict:
    return {
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 1},
    }


async def _call(svc: LLMService, provider: str, model: str) -> str:
    return await svc.call_llm(
        provider, "sys", "hello", "the-key", model=model, session_id="conv-1"
    )


async def _stream(svc: LLMService, provider: str, model: str) -> list[str]:
    return [
        t
        async for t in svc.stream_llm(
            provider,
            "sys",
            [{"role": "user", "content": "hello"}],
            "the-key",
            model=model,
            session_id="conv-1",
        )
    ]


async def _tool_round(svc: LLMService, provider: str, model: str, messages=None):
    return await svc.call_llm_with_tools(
        provider,
        system_prompt="sys",
        messages=messages or [{"role": "user", "content": "what loss?"}],
        tools=[_SEARCH_TOOL],
        api_key="the-key",
        model=model,
        session_id="conv-1",
    )


# --- Responses ---------------------------------------------------------------


@pytest.mark.asyncio
class TestResponses:
    @pytest.mark.parametrize("provider", KEY_PATHS)
    async def test_a_call_speaks_responses(self, provider):
        _learn(provider, "grok-4.7", "responses")
        with respx.mock:
            route = respx.post(f"{BASES[provider]}/responses").mock(
                return_value=httpx.Response(200, json=_response_body("hello back"))
            )
            async with httpx.AsyncClient() as client:
                svc = LLMService(http_client=client)
                text = await _call(svc, provider, "grok-4.7")

        assert text == "hello back"
        request = route.calls[0].request
        assert request.headers["authorization"] == "Bearer the-key"
        assert request.headers[OPENCODE_SESSION_HEADER] == "conv-1"
        body = json.loads(request.content)
        assert body == {
            "model": "grok-4.7",
            "instructions": "sys",
            "input": [{"role": "user", "content": "hello"}],
            "store": False,
        }
        assert (svc.last_model, svc.last_provider) == ("grok-4.7", provider)
        # Already in OpenAI accounting: credits mean the same as on chat.
        assert svc.last_usage == TokenUsage(1251, 64, 1152)

    @pytest.mark.parametrize("provider", KEY_PATHS)
    async def test_a_stream_speaks_responses(self, provider):
        _learn(provider, "grok-4.7", "responses")
        with respx.mock:
            route = respx.post(f"{BASES[provider]}/responses").mock(
                return_value=_responses_stream(["Hel", "lo"])
            )
            async with httpx.AsyncClient() as client:
                svc = LLMService(http_client=client)
                tokens = await _stream(svc, provider, "grok-4.7")

        assert tokens == ["Hel", "lo"]  # reasoning summaries are not the reply
        body = json.loads(route.calls[0].request.content)
        assert body["stream"] is True
        assert "temperature" not in body
        assert svc.last_stream_usage == TokenUsage(20, 7, 0)

    @pytest.mark.parametrize("provider", KEY_PATHS)
    async def test_a_tool_round_speaks_responses(self, provider):
        _learn(provider, "grok-4.7", "responses")
        output = [
            {"type": "reasoning", "id": "rs_1", "encrypted_content": "enc"},
            {
                "type": "function_call",
                "id": "fc_1",
                "call_id": "call_1",
                "name": "search",
                "arguments": '{"q": "loss"}',
            },
        ]
        with respx.mock:
            route = respx.post(f"{BASES[provider]}/responses").mock(
                return_value=httpx.Response(200, json=_response_body(output=output))
            )
            async with httpx.AsyncClient() as client:
                svc = LLMService(http_client=client)
                response = await _tool_round(svc, provider, "grok-4.7")

        body = json.loads(route.calls[0].request.content)
        assert body["tools"][0]["name"] == "search"  # flat, not nested
        assert body["tool_choice"] == "auto"
        assert body["include"] == ["reasoning.encrypted_content"]
        assert body["store"] is False
        assert [(c.id, c.name, c.arguments) for c in response.tool_calls] == [
            ("call_1", "search", {"q": "loss"})
        ]
        assert response.raw_message[NATIVE_KEY]["items"] == output
        assert svc.last_usage == TokenUsage(1251, 64, 1152)

    async def test_the_next_round_replays_the_same_models_items(self):
        _learn("opencode-go", "grok-4.7", "responses")
        output = [
            {"type": "reasoning", "id": "rs_1", "encrypted_content": "enc"},
            {
                "type": "function_call",
                "id": "fc_1",
                "call_id": "call_1",
                "name": "search",
                "arguments": "{}",
            },
        ]
        with respx.mock:
            route = respx.post(f"{OPENCODE_BASE_URL}/responses").mock(
                side_effect=[
                    httpx.Response(200, json=_response_body(output=output)),
                    httpx.Response(200, json=_response_body("done")),
                ]
            )
            async with httpx.AsyncClient() as client:
                svc = LLMService(http_client=client)
                first = await _tool_round(svc, "opencode-go", "grok-4.7")
                history = [
                    {"role": "user", "content": "what loss?"},
                    first.raw_message,
                    {"role": "tool", "tool_call_id": "call_1", "content": "found"},
                ]
                second = await _tool_round(svc, "opencode-go", "grok-4.7", history)

        assert second.content == "done"
        replayed = json.loads(route.calls[1].request.content)["input"]
        assert replayed[1:3] == output  # encrypted reasoning included
        assert NATIVE_KEY not in json.dumps(replayed)

    async def test_a_failed_response_is_a_provider_error(self):
        _learn("opencode-go", "grok-4.7", "responses")
        failed = {
            **_response_body(),
            "status": "failed",
            "error": {"code": "server_error", "message": "upstream died"},
        }
        with respx.mock:
            respx.post(f"{OPENCODE_BASE_URL}/responses").mock(
                return_value=httpx.Response(200, json=failed)
            )
            async with httpx.AsyncClient() as client:
                with pytest.raises(LLMProviderError, match="upstream died"):
                    await _call(
                        LLMService(http_client=client), "opencode-go", "grok-4.7"
                    )


# --- Messages ----------------------------------------------------------------


@pytest.fixture
def opencode_messages(monkeypatch):
    """The OpenCode Messages client, swapped for a stub that records how it was made."""
    stub = StubAnthropic()
    made: list[tuple[str, str]] = []

    def factory(base_url, api_key):
        made.append((base_url, api_key))
        return stub

    monkeypatch.setattr(llm_module, "get_opencode_messages_client", factory)
    return SimpleNamespace(stub=stub, made=made)


@pytest.mark.asyncio
class TestMessages:
    @pytest.mark.parametrize(
        "provider, base",
        [
            ("opencode", "https://opencode.ai/zen/go"),
            ("opencode-go", "https://opencode.ai/zen/go"),
            ("opencode-zen", "https://opencode.ai/zen"),
        ],
    )
    async def test_a_call_speaks_messages_plainly(
        self, opencode_messages, provider, base
    ):
        _learn(provider, "claude-haiku-5-5", "messages")
        opencode_messages.stub.messages.create.return_value = _message(
            [{"type": "text", "text": "hello back"}],
            usage={
                "input_tokens": 19,
                "output_tokens": 6,
                "cache_read_input_tokens": 0,
            },
        )
        svc = LLMService(http_client=httpx.AsyncClient())

        text = await _call(svc, provider, "claude-haiku-5-5")

        assert text == "hello back"
        assert opencode_messages.made == [(base, "the-key")]
        kwargs = opencode_messages.stub.messages.create.await_args.kwargs
        # Plain: no temperature, and none of Claude direct's extras.
        assert kwargs == {
            "model": "claude-haiku-5-5",
            "max_tokens": 16_000,
            "system": "sys",
            "messages": [{"role": "user", "content": "hello"}],
            "extra_headers": {OPENCODE_SESSION_HEADER: "conv-1"},
        }
        assert not opencode_messages.stub.beta.messages.create.called
        assert (svc.last_model, svc.last_provider) == ("claude-haiku-5-5", provider)
        assert svc.last_usage == TokenUsage(19, 6, 0)

    async def test_a_stream_speaks_messages(self, opencode_messages):
        _learn("opencode-go", "minimax-m2.7", "messages")
        endpoint = opencode_messages.stub.messages
        endpoint.stream_texts = ["O", "k."]
        endpoint.stream_final = _message(
            [{"type": "text", "text": "Ok."}],
            model="minimax-m2.7",
            usage={"input_tokens": 20, "output_tokens": 22},
        )
        svc = LLMService(http_client=httpx.AsyncClient())

        tokens = await _stream(svc, "opencode-go", "minimax-m2.7")

        assert tokens == ["O", "k."]
        assert endpoint.stream_calls[0]["extra_headers"] == {
            OPENCODE_SESSION_HEADER: "conv-1"
        }
        assert "output_config" not in endpoint.stream_calls[0]
        assert svc.last_stream_usage == TokenUsage(20, 22, None)

    async def test_a_tool_round_speaks_messages_and_tags_its_blocks(
        self, opencode_messages
    ):
        _learn("opencode", "minimax-m2.7", "messages")
        opencode_messages.stub.messages.create.return_value = _message(
            [
                {"type": "thinking", "thinking": "hm", "signature": "mm-sig"},
                {"type": "tool_use", "id": "t1", "name": "search", "input": {"q": "x"}},
            ],
            model="minimax-m2.7",
            stop_reason="tool_use",
        )
        svc = LLMService(http_client=httpx.AsyncClient())

        response = await _tool_round(svc, "opencode", "minimax-m2.7")

        kwargs = opencode_messages.stub.messages.create.await_args.kwargs
        assert kwargs["tools"][0]["name"] == "search"
        assert kwargs["tool_choice"] == {"type": "auto"}
        for claude_only in ("cache_control", "thinking", "output_config", "fallbacks"):
            assert claude_only not in kwargs
        native = response.raw_message[NATIVE_KEY]
        assert (native["format"], native["provider"], native["model"]) == (
            "messages",
            "opencode",
            "minimax-m2.7",
        )

    async def test_claude_native_turns_are_rebuilt_for_an_opencode_messages_model(
        self, opencode_messages
    ):
        # A conversation that ran on Claude direct, now on OpenCode's Haiku:
        # Claude's signed thinking must not be replayed to another endpoint.
        _learn("opencode", "claude-haiku-5-5", "messages")
        opencode_messages.stub.messages.create.return_value = _message(
            [{"type": "text", "text": "done"}]
        )
        history = [
            {"role": "user", "content": "q"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "t1", "function": {"name": "search", "arguments": "{}"}}
                ],
                NATIVE_KEY: {
                    "format": "messages",
                    "provider": "anthropic",
                    "model": "claude-haiku-5-5",
                    "items": [{"type": "thinking", "thinking": "", "signature": "s"}],
                },
            },
            {"role": "tool", "tool_call_id": "t1", "content": "found"},
        ]
        svc = LLMService(http_client=httpx.AsyncClient())

        await _tool_round(svc, "opencode", "claude-haiku-5-5", history)

        sent = opencode_messages.stub.messages.create.await_args.kwargs["messages"]
        assert sent[1] == {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "t1", "name": "search", "input": {}}
            ],
        }

    async def test_an_opencode_error_keeps_its_type(self, opencode_messages):
        _learn("opencode-go", "claude-haiku-5-5", "messages")
        request = httpx2.Request("POST", "https://opencode.ai/zen/go/v1/messages")
        opencode_messages.stub.messages.create.side_effect = anthropic.APIStatusError(
            "unavailable",
            response=httpx2.Response(400, request=request),
            body={
                "type": "error",
                "error": {
                    "type": "server_error",
                    "message": "Upstream request failed: Model is unavailable.",
                },
            },
        )
        svc = LLMService(http_client=httpx.AsyncClient())

        with pytest.raises(LLMProviderError) as exc:
            await _call(svc, "opencode-go", "claude-haiku-5-5")

        assert type(exc.value).__name__ == "ModelUnavailableError"
        assert exc.value.provider == "opencode-go"


# --- detection and self-healing ---------------------------------------------


def _refusing_chat(base: str):
    return respx.post(f"{base}/chat/completions").mock(
        return_value=httpx.Response(400, json=REFUSED)
    )


@pytest.mark.asyncio
class TestSelfHealing:
    @pytest.mark.parametrize("provider", KEY_PATHS)
    async def test_a_refused_call_is_detected_retried_and_remembered(self, provider):
        base = BASES[provider]
        with respx.mock:
            chat = _refusing_chat(base)
            messages = respx.post(f"{base}/messages").mock(
                return_value=httpx.Response(400, json=REFUSED)
            )
            responses = respx.post(f"{base}/responses").mock(
                side_effect=[
                    httpx.Response(400, json=INVALID),  # the probe: accepted
                    httpx.Response(200, json=_response_body("first")),
                    httpx.Response(200, json=_response_body("second")),
                ]
            )
            async with httpx.AsyncClient() as client:
                svc = LLMService(http_client=client)
                first = await _call(svc, provider, "gpt-6-luna")
                second = await _call(svc, provider, "gpt-6-luna")

        assert (first, second) == ("first", "second")
        assert (
            model_formats.format_for(
                "opencode-zen" if provider == "opencode-zen" else "opencode-go",
                "gpt-6-luna",
            )
            == "responses"
        )
        # Chat once (refused), Messages once (probe), then Responses only.
        assert (chat.call_count, messages.call_count, responses.call_count) == (1, 1, 3)
        # The probe sent the key both ways: Messages wants x-api-key.
        assert messages.calls[0].request.headers["x-api-key"] == "the-key"

    async def test_a_refused_stream_heals_before_its_first_token(self):
        with respx.mock:
            _refusing_chat(OPENCODE_BASE_URL)
            respx.post(f"{OPENCODE_BASE_URL}/messages").mock(
                return_value=httpx.Response(400, json=REFUSED)
            )
            respx.post(f"{OPENCODE_BASE_URL}/responses").mock(
                side_effect=[
                    httpx.Response(400, json=INVALID),
                    _responses_stream(["he", "aled"]),
                ]
            )
            async with httpx.AsyncClient() as client:
                tokens = await _stream(
                    LLMService(http_client=client), "opencode-go", "grok-4.7"
                )

        assert tokens == ["he", "aled"]
        assert model_formats.format_for("opencode-go", "grok-4.7") == "responses"

    async def test_a_refused_tool_round_heals(self, opencode_messages):
        opencode_messages.stub.messages.create.return_value = _message(
            [{"type": "text", "text": "healed"}]
        )
        with respx.mock:
            _refusing_chat(OPENCODE_BASE_URL)
            respx.post(f"{OPENCODE_BASE_URL}/messages").mock(
                return_value=httpx.Response(400, json=INVALID)
            )
            async with httpx.AsyncClient() as client:
                response = await _tool_round(
                    LLMService(http_client=client), "opencode-go", "claude-haiku-5-5"
                )

        assert response.content == "healed"
        assert model_formats.format_for("opencode-go", "claude-haiku-5-5") == "messages"

    async def test_a_second_refusal_is_not_retried_again(self):
        # Stored as Responses, refused there, and refused on every other format.
        _learn("opencode-go", "gpt-6-luna", "responses")
        with respx.mock:
            responses = respx.post(f"{OPENCODE_BASE_URL}/responses").mock(
                return_value=httpx.Response(400, json=REFUSED)
            )
            _refusing_chat(OPENCODE_BASE_URL)
            respx.post(f"{OPENCODE_BASE_URL}/messages").mock(
                return_value=httpx.Response(400, json=REFUSED)
            )
            async with httpx.AsyncClient() as client:
                with pytest.raises(ModelUnsupportedError):
                    await _call(
                        LLMService(http_client=client), "opencode-go", "gpt-6-luna"
                    )

        assert responses.call_count == 1
        assert model_formats.is_unsupported("opencode-go", "gpt-6-luna")

    async def test_a_model_known_to_refuse_everything_is_not_called(self):
        _learn("opencode-go", "omen-beta", "none")
        with respx.mock:  # any request would fail as unmocked
            async with httpx.AsyncClient() as client:
                with pytest.raises(ModelUnsupportedError):
                    await _call(
                        LLMService(http_client=client), "opencode-go", "omen-beta"
                    )


# --- the fallback ladder across formats -------------------------------------


@pytest.mark.asyncio
class TestLadderAcrossFormats:
    @pytest.fixture(autouse=True)
    def _fallback(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "deepseek-v4-flash")

    async def test_a_responses_primary_that_5xxes_falls_back_to_chat(self):
        _learn("opencode", "grok-4.7", "responses")
        with respx.mock:
            respx.post(f"{OPENCODE_BASE_URL}/responses").mock(
                return_value=httpx.Response(502, text="bad gateway")
            )
            chat = respx.post(f"{OPENCODE_BASE_URL}/chat/completions").mock(
                return_value=httpx.Response(200, json=_chat_body())
            )
            async with httpx.AsyncClient() as client:
                svc = LLMService(http_client=client)
                text = await _call(svc, "opencode", "grok-4.7")

        assert text == "from chat"
        assert json.loads(chat.calls[0].request.content)["model"] == "deepseek-v4-flash"
        assert svc.last_model == "deepseek-v4-flash"

    async def test_our_key_falls_back_from_a_model_known_to_refuse_everything(self):
        _learn("opencode", "omen-beta", "none")
        with respx.mock:
            chat = respx.post(f"{OPENCODE_BASE_URL}/chat/completions").mock(
                return_value=httpx.Response(200, json=_chat_body())
            )
            async with httpx.AsyncClient() as client:
                text = await _call(
                    LLMService(http_client=client), "opencode", "omen-beta"
                )

        assert text == "from chat"
        assert [json.loads(c.request.content)["model"] for c in chat.calls] == [
            "deepseek-v4-flash"
        ]

    async def test_the_fallback_itself_may_speak_another_format(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "grok-4.7")
        _learn("opencode", "grok-4.7", "responses")
        with respx.mock:
            respx.post(f"{OPENCODE_BASE_URL}/chat/completions").mock(
                return_value=httpx.Response(503, text="down")
            )
            respx.post(f"{OPENCODE_BASE_URL}/responses").mock(
                return_value=_responses_stream(["from ", "grok"])
            )
            async with httpx.AsyncClient() as client:
                tokens = await _stream(
                    LLMService(http_client=client), "opencode", "glm-5.3"
                )

        assert tokens == ["from ", "grok"]
