"""Claude-served app-key aliases: routing, request shape, and silent fallback.

The fallback is silent to users, so these tests are what stands between a
malformed Claude request and every Claude call quietly landing on OpenCode.
The request-shape assertions are exact on purpose — Haiku 5.5 and Sonnet 5.5
reject the sampling params every other path sends.
"""

import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import anthropic
import httpx2
import pytest
from anthropic.types import Message
from anthropic.types.beta import BetaMessage

from app.core.config import settings
from app.services.native_turns import NATIVE_KEY
from app.services.exceptions import LLMProviderError
from app.services.llm_service import (
    LLMService,
    TokenUsage,
    default_model_for,
    resolve_app_model,
)
from app.services.usage_service import effective_provider

_HAIKU = "claude-haiku-5-5"
_SONNET = "claude-sonnet-5-5"
_BINDING_BETA = "thinking-binding-controls-2026-08-01"
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")

_SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "search",
        "description": "Search the paper",
        "parameters": {"type": "object", "properties": {"q": {"type": "string"}}},
    },
}


def _message(
    content,
    *,
    model=_HAIKU,
    stop_reason="end_turn",
    usage=None,
    beta=False,
    stop_details=None,
):
    cls = BetaMessage if beta else Message
    return cls.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_details": stop_details,
            "stop_sequence": None,
            "usage": usage or {"input_tokens": 10, "output_tokens": 5},
        }
    )


def _refusal(*, beta=False):
    return _message(
        [],
        stop_reason="refusal",
        stop_details={
            "type": "refusal",
            "category": "frontier_llm",
            "explanation": "x",
        },
        beta=beta,
    )


def _status_error(status, kind, message):
    response = httpx2.Response(status, request=_REQUEST)
    body = {"type": "error", "error": {"type": kind, "message": message}}
    return anthropic.APIStatusError(message, response=response, body=body)


class _Stream:
    def __init__(self, texts, final):
        self.text_stream = self._texts(texts)
        self._final = final

    @staticmethod
    async def _texts(texts):
        for text in texts:
            yield text

    async def get_final_message(self):
        return self._final


class _StreamManager:
    def __init__(self, texts, final, error):
        self._texts, self._final, self._error = texts, final, error

    async def __aenter__(self):
        if self._error is not None:
            raise self._error
        return _Stream(self._texts, self._final)

    async def __aexit__(self, *exc):
        return False


class _Endpoint:
    """Stands in for ``client.messages`` / ``client.beta.messages``."""

    def __init__(self):
        self.create = AsyncMock()
        self.stream_calls: list[dict] = []
        self.stream_texts: list[str] = []
        self.stream_final = None
        self.stream_error = None

    def stream(self, **kwargs):
        self.stream_calls.append(kwargs)
        return _StreamManager(self.stream_texts, self.stream_final, self.stream_error)


class StubAnthropic:
    def __init__(self):
        self.messages = _Endpoint()
        self.beta = SimpleNamespace(messages=_Endpoint())


def _opencode_http(content="fallback reply", message=None):
    """httpx client double for the OpenCode leg of a fallback."""
    resp = MagicMock()
    resp.status_code = 200
    resp.raise_for_status = MagicMock()
    resp.json.return_value = {
        "choices": [{"message": message or {"role": "assistant", "content": content}}]
    }
    client = AsyncMock()
    client.post = AsyncMock(return_value=resp)
    return client


async def _collect(stream):
    return "".join([token async for token in stream])


async def _agen(tokens):
    for token in tokens:
        yield token


# --- routing ---------------------------------------------------------------


class TestRouting:
    def test_claude_rows_route_to_anthropic_with_their_fallback(self, claude_catalog):
        route = resolve_app_model("paper-fast")
        assert (route.provider, route.upstream, route.alias_used, route.fallback) == (
            "anthropic",
            _HAIKU,
            "paper-fast",
            "deepseek-v4.1-flash",
        )

    def test_opencode_rows_and_raw_ids_stay_on_opencode(self, claude_catalog):
        assert resolve_app_model("paper-balanced").provider == "opencode"
        raw = resolve_app_model("ox-alpha-free")
        assert (raw.provider, raw.upstream, raw.fallback) == (
            "opencode",
            "ox-alpha-free",
            None,
        )

    def test_moving_the_default_to_claude_keeps_it_the_default(self, claude_catalog):
        assert default_model_for("opencode") == "paper-fast"


# --- one-shot calls ----------------------------------------------------------


class TestOneShot:
    async def test_haiku_request_shape(self, claude_catalog):
        stub = StubAnthropic()
        stub.messages.create.return_value = _message(
            [
                {"type": "thinking", "thinking": "", "signature": "s"},
                {"type": "text", "text": "A short answer."},
            ],
            usage={
                "input_tokens": 10,
                "output_tokens": 5,
                "cache_read_input_tokens": 3,
                "cache_creation_input_tokens": 2,
            },
        )
        svc = LLMService(http_client=AsyncMock(), anthropic_client=stub)

        result = await svc.call_llm(
            "opencode", "sys", "user", "oc-key", model="paper-fast"
        )

        assert result == "A short answer."
        stub.beta.messages.create.assert_not_awaited()
        assert stub.messages.create.await_args.kwargs == {
            "model": _HAIKU,
            "max_tokens": 16_000,
            "system": "sys",
            "messages": [{"role": "user", "content": "user"}],
            "output_config": {"effort": "low"},
        }
        assert (svc.last_provider, svc.last_model, svc.last_model_alias) == (
            "anthropic",
            _HAIKU,
            "paper-fast",
        )
        assert svc.last_usage == TokenUsage(
            input_tokens=15, output_tokens=5, cached_tokens=3
        )

    async def test_sonnet_opts_into_the_server_side_refusal_rescue(
        self, claude_catalog
    ):
        stub = StubAnthropic()
        # A rescued request answers as another Claude model; telemetry follows it.
        stub.beta.messages.create.return_value = _message(
            [{"type": "text", "text": "rescued"}], model="claude-sonnet-5", beta=True
        )
        svc = LLMService(http_client=AsyncMock(), anthropic_client=stub)

        result = await svc.call_llm(
            "opencode", "sys", "user", "oc-key", model="paper-smart"
        )

        assert result == "rescued"
        stub.messages.create.assert_not_awaited()
        kwargs = stub.beta.messages.create.await_args.kwargs
        assert kwargs["betas"] == [_FALLBACK_BETA]
        assert kwargs["fallbacks"] == "default"
        assert kwargs["model"] == _SONNET
        assert "temperature" not in kwargs
        assert svc.last_model == "claude-sonnet-5"
        assert svc.last_model_alias == "paper-smart"

    async def test_effort_is_an_admin_knob(self, claude_catalog, monkeypatch):
        monkeypatch.setattr(settings, "ANTHROPIC_EFFORT", "high")
        stub = StubAnthropic()
        stub.messages.create.return_value = _message([{"type": "text", "text": "x"}])
        svc = LLMService(http_client=AsyncMock(), anthropic_client=stub)

        await svc.call_llm("opencode", "sys", "user", "oc-key", model="paper-fast")

        assert stub.messages.create.await_args.kwargs["output_config"] == {
            "effort": "high"
        }


class TestSilentFallback:
    @pytest.mark.parametrize(
        ("failure", "level", "reason"),
        [
            (
                _status_error(402, "billing_error", "Your credit balance is too low"),
                logging.WARNING,
                "pool exhausted",
            ),
            (
                _status_error(
                    400,
                    "invalid_request_error",
                    "You have reached your specified API usage limits",
                ),
                logging.WARNING,
                "pool exhausted",
            ),
            (
                _status_error(429, "rate_limit_error", "slow down"),
                logging.WARNING,
                "rate limit",
            ),
            (
                _status_error(529, "overloaded_error", "overloaded"),
                logging.WARNING,
                "unavailable",
            ),
            (
                anthropic.APIConnectionError(request=_REQUEST),
                logging.WARNING,
                "unavailable",
            ),
            (
                _status_error(
                    400, "invalid_request_error", "temperature is not supported"
                ),
                logging.ERROR,
                "rejected the request",
            ),
        ],
    )
    async def test_every_claude_failure_lands_on_the_alias_fallback(
        self, claude_catalog, caplog, failure, level, reason
    ):
        stub = StubAnthropic()
        stub.messages.create.side_effect = failure
        http = _opencode_http("fallback reply")
        svc = LLMService(http_client=http, anthropic_client=stub)

        with caplog.at_level(logging.WARNING, logger="app.services.llm_service"):
            result = await svc.call_llm(
                "opencode", "sys", "user", "oc-key", model="paper-fast"
            )

        assert result == "fallback reply"
        assert http.post.await_args.kwargs["json"]["model"] == "deepseek-v4.1-flash"
        assert svc.last_provider == "opencode"
        assert svc.last_model == "deepseek-v4.1-flash"
        # Fallback calls carry no alias, so they price at the neutral 1.0x.
        assert svc.last_model_alias is None
        leaving = [r for r in caplog.records if "Leaving Claude" in r.getMessage()]
        assert len(leaving) == 1
        assert leaving[0].levelno == level
        assert reason in leaving[0].getMessage()

    async def test_refusal_falls_back(self, claude_catalog, caplog):
        stub = StubAnthropic()
        stub.messages.create.return_value = _refusal()
        http = _opencode_http("fallback reply")
        svc = LLMService(http_client=http, anthropic_client=stub)

        with caplog.at_level(logging.WARNING, logger="app.services.llm_service"):
            result = await svc.call_llm(
                "opencode", "sys", "user", "oc-key", model="paper-fast"
            )

        assert result == "fallback reply"
        assert "declined (frontier_llm)" in caplog.text

    async def test_missing_key_goes_straight_to_the_fallback(self, claude_catalog):
        # conftest nulls ANTHROPIC_API_KEY, so there is no process-wide client.
        http = _opencode_http("fallback reply")
        svc = LLMService(http_client=http)

        result = await svc.call_llm(
            "opencode", "sys", "user", "oc-key", model="paper-fast"
        )

        assert result == "fallback reply"
        assert http.post.await_args.kwargs["json"]["model"] == "deepseek-v4.1-flash"

    async def test_row_without_a_fallback_uses_the_global_one(self, claude_catalog):
        for entry in claude_catalog:
            if entry["id"] == "paper-fast":
                entry["fallback_model"] = None
        http = _opencode_http("fallback reply")
        svc = LLMService(http_client=http)

        await svc.call_llm("opencode", "sys", "user", "oc-key", model="paper-fast")

        assert http.post.await_args.kwargs["json"]["model"] == "ox-alpha-free"

    async def test_nowhere_to_fall_back_raises(self, claude_catalog, monkeypatch):
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", None)
        for entry in claude_catalog:
            if entry["id"] == "paper-fast":
                entry["fallback_model"] = None
        svc = LLMService(http_client=_opencode_http())

        with pytest.raises(LLMProviderError, match="ANTHROPIC_API_KEY"):
            await svc.call_llm("opencode", "sys", "user", "oc-key", model="paper-fast")

    async def test_the_opencode_ladder_still_runs_after_claude(self, claude_catalog):
        svc = LLMService(http_client=AsyncMock())
        svc.call_opencode = AsyncMock(
            side_effect=[LLMProviderError("opencode", 503, "down"), "second fallback"]
        )

        result = await svc.call_llm(
            "opencode", "sys", "user", "oc-key", model="paper-fast"
        )

        assert result == "second fallback"
        models = [c.kwargs["model"] for c in svc.call_opencode.await_args_list]
        assert models == ["deepseek-v4.1-flash", "ox-alpha-free"]


# --- agent tool rounds -------------------------------------------------------


class TestToolRounds:
    async def test_tool_round_request_shape(self, claude_catalog):
        stub = StubAnthropic()
        stub.beta.messages.create.return_value = _message(
            [
                {"type": "thinking", "thinking": "", "signature": "sig-1"},
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "search",
                    "input": {"q": "loss"},
                },
            ],
            model=_SONNET,
            stop_reason="tool_use",
            beta=True,
        )
        svc = LLMService(http_client=AsyncMock(), anthropic_client=stub)

        response = await svc.call_llm_with_tools(
            "opencode",
            system_prompt="sys",
            messages=[{"role": "user", "content": "what loss?"}],
            tools=[_SEARCH_TOOL],
            api_key="oc-key",
            model="paper-smart",
        )

        kwargs = stub.beta.messages.create.await_args.kwargs
        assert kwargs["betas"] == [_BINDING_BETA, _FALLBACK_BETA]
        assert kwargs["thinking"] == {
            "type": "adaptive",
            "block_binding": {"prefix_mismatch_behavior": "drop_block"},
        }
        assert kwargs["tool_choice"] == {"type": "auto"}
        assert kwargs["cache_control"] == {"type": "ephemeral"}
        assert kwargs["output_config"] == {"effort": "medium"}
        assert kwargs["fallbacks"] == "default"
        assert (
            kwargs["tools"][0]["input_schema"] == _SEARCH_TOOL["function"]["parameters"]
        )
        assert "temperature" not in kwargs

        assert [(c.id, c.name, c.arguments) for c in response.tool_calls] == [
            ("toolu_1", "search", {"q": "loss"})
        ]
        native = response.raw_message[NATIVE_KEY]
        assert native["items"][0]["signature"] == "sig-1"
        # Tagged with the model the round asked for: the next round asks it too.
        assert (native["format"], native["provider"], native["model"]) == (
            "messages",
            "anthropic",
            kwargs["model"],
        )

    async def test_haiku_tool_round_sends_no_server_fallback(self, claude_catalog):
        stub = StubAnthropic()
        stub.beta.messages.create.return_value = _message(
            [{"type": "text", "text": "done"}], beta=True
        )
        svc = LLMService(http_client=AsyncMock(), anthropic_client=stub)

        await svc.call_llm_with_tools(
            "opencode",
            system_prompt="sys",
            messages=[{"role": "user", "content": "q"}],
            tools=[_SEARCH_TOOL],
            api_key="oc-key",
            model="paper-fast",
        )

        kwargs = stub.beta.messages.create.await_args.kwargs
        assert kwargs["betas"] == [_BINDING_BETA]
        assert "fallbacks" not in kwargs

    async def test_next_round_replays_claudes_blocks_verbatim(self, claude_catalog):
        stub = StubAnthropic()
        stub.beta.messages.create.side_effect = [
            _message(
                [
                    {"type": "thinking", "thinking": "", "signature": "sig-1"},
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "search",
                        "input": {"q": "x"},
                    },
                ],
                stop_reason="tool_use",
                beta=True,
            ),
            _message([{"type": "text", "text": "final"}], beta=True),
        ]
        svc = LLMService(http_client=AsyncMock(), anthropic_client=stub)
        history = [{"role": "user", "content": "q"}]

        first = await svc.call_llm_with_tools(
            "opencode",
            system_prompt="sys",
            messages=history,
            tools=[_SEARCH_TOOL],
            api_key="k",
            model="paper-fast",
        )
        history.append(first.raw_message)
        history.append({"role": "tool", "tool_call_id": "toolu_1", "content": "found"})
        await svc.call_llm_with_tools(
            "opencode",
            system_prompt="sys",
            messages=history,
            tools=[_SEARCH_TOOL],
            api_key="k",
            model="paper-fast",
        )

        sent = stub.beta.messages.create.await_args.kwargs["messages"]
        assert sent[1] == {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "", "signature": "sig-1"},
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "search",
                    "input": {"q": "x"},
                },
            ],
        }
        assert sent[2] == {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "toolu_1", "content": "found"}
            ],
        }

    async def test_mid_loop_fallback_strips_claudes_native_blocks(self, claude_catalog):
        stub = StubAnthropic()
        stub.beta.messages.create.side_effect = _status_error(
            529, "overloaded_error", "busy"
        )
        http = _opencode_http(
            message={"role": "assistant", "content": "answered on OpenCode"}
        )
        svc = LLMService(http_client=http, anthropic_client=stub)
        history = [
            {"role": "user", "content": "q"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "toolu_1",
                        "type": "function",
                        "function": {"name": "search", "arguments": "{}"},
                    }
                ],
                NATIVE_KEY: {
                    "format": "messages",
                    "provider": "anthropic",
                    "model": "claude-sonnet-5-5",
                    "items": [{"type": "thinking", "thinking": "", "signature": "s"}],
                },
            },
            {"role": "tool", "tool_call_id": "toolu_1", "content": "found"},
        ]

        response = await svc.call_llm_with_tools(
            "opencode",
            system_prompt="sys",
            messages=history,
            tools=[_SEARCH_TOOL],
            api_key="oc-key",
            model="paper-smart",
        )

        assert response.content == "answered on OpenCode"
        payload = http.post.await_args.kwargs["json"]
        assert payload["model"] == "glm-5.3"
        assert NATIVE_KEY not in json.dumps(payload)
        # The loop's own history keeps the blocks for the next Claude round.
        assert NATIVE_KEY in history[1]


# --- streaming -----------------------------------------------------------------


class TestStreaming:
    async def test_stream_yields_text_and_records_usage(self, claude_catalog):
        stub = StubAnthropic()
        stub.messages.stream_texts = ["Hel", "lo"]
        stub.messages.stream_final = _message(
            [{"type": "text", "text": "Hello"}],
            usage={"input_tokens": 40, "output_tokens": 2},
        )
        svc = LLMService(http_client=AsyncMock(), anthropic_client=stub)

        text = await _collect(
            svc.stream_llm(
                "opencode",
                "sys",
                [{"role": "user", "content": "hi"}],
                "k",
                model="paper-fast",
            )
        )

        assert text == "Hello"
        call = stub.messages.stream_calls[0]
        assert call["output_config"] == {"effort": "low"}
        assert call["messages"] == [
            {"role": "user", "content": [{"type": "text", "text": "hi"}]}
        ]
        assert "temperature" not in call
        assert svc.last_stream_usage == TokenUsage(
            input_tokens=40, output_tokens=2, cached_tokens=None
        )
        assert svc.last_provider == "anthropic"

    async def test_refusal_before_any_text_falls_back(self, claude_catalog):
        stub = StubAnthropic()
        stub.messages.stream_final = _refusal()
        svc = LLMService(http_client=AsyncMock(), anthropic_client=stub)
        svc.stream_opencode = MagicMock(
            side_effect=lambda *a, **k: _agen(["from ", "OpenCode"])
        )

        text = await _collect(
            svc.stream_llm(
                "opencode",
                "sys",
                [{"role": "user", "content": "hi"}],
                "k",
                model="paper-fast",
            )
        )

        assert text == "from OpenCode"
        assert svc.stream_opencode.call_args.kwargs["model"] == "deepseek-v4.1-flash"

    async def test_error_before_first_token_falls_back(self, claude_catalog):
        stub = StubAnthropic()
        stub.beta.messages.stream_error = _status_error(529, "overloaded_error", "busy")
        svc = LLMService(http_client=AsyncMock(), anthropic_client=stub)
        svc.stream_opencode = MagicMock(side_effect=lambda *a, **k: _agen(["ok"]))

        text = await _collect(
            svc.stream_llm(
                "opencode",
                "sys",
                [{"role": "user", "content": "hi"}],
                "k",
                model="paper-smart",
            )
        )

        assert text == "ok"
        assert svc.stream_opencode.call_args.kwargs["model"] == "glm-5.3"

    async def test_refusal_after_text_just_ends_the_stream(self, claude_catalog):
        stub = StubAnthropic()
        stub.messages.stream_texts = ["partial"]
        stub.messages.stream_final = _refusal()
        svc = LLMService(http_client=AsyncMock(), anthropic_client=stub)
        svc.stream_opencode = MagicMock()

        text = await _collect(
            svc.stream_llm(
                "opencode",
                "sys",
                [{"role": "user", "content": "hi"}],
                "k",
                model="paper-fast",
            )
        )

        assert text == "partial"
        svc.stream_opencode.assert_not_called()


# --- telemetry -------------------------------------------------------------------


class TestEffectiveProvider:
    async def test_records_who_actually_answered(self, claude_catalog):
        stub = StubAnthropic()
        stub.messages.create.return_value = _message([{"type": "text", "text": "x"}])
        svc = LLMService(http_client=AsyncMock(), anthropic_client=stub)

        await svc.call_llm("opencode", "sys", "user", "oc-key", model="paper-fast")

        assert effective_provider(svc, "opencode") == "anthropic"

    def test_falls_back_to_the_call_site_value(self):
        assert effective_provider(MagicMock(), "opencode") == "opencode"
        assert (
            effective_provider(SimpleNamespace(last_provider=None), "opencode-go")
            == "opencode-go"
        )


class TestOpenCodeRowFallback:
    """fallback_model means the same thing on every app-key row."""

    async def test_an_opencode_row_retries_on_its_own_fallback(self, claude_catalog):
        for entry in claude_catalog:
            if entry["id"] == "paper-balanced":
                entry["fallback_model"] = "deepseek-v4.1-flash"
        svc = LLMService(http_client=AsyncMock())
        svc.call_opencode = AsyncMock(
            side_effect=[LLMProviderError("opencode", 503, "down"), "rescued"]
        )

        result = await svc.call_llm(
            "opencode", "sys", "user", "oc-key", model="paper-balanced"
        )

        assert result == "rescued"
        models = [c.kwargs["model"] for c in svc.call_opencode.await_args_list]
        assert models == ["paper-balanced", "deepseek-v4.1-flash"]

    async def test_an_opencode_row_without_one_keeps_the_global_fallback(
        self, claude_catalog
    ):
        svc = LLMService(http_client=AsyncMock())
        svc.call_opencode = AsyncMock(
            side_effect=[LLMProviderError("opencode", 503, "down"), "rescued"]
        )

        await svc.call_llm("opencode", "sys", "user", "oc-key", model="paper-balanced")

        assert svc.call_opencode.await_args_list[1].kwargs["model"] == "ox-alpha-free"
