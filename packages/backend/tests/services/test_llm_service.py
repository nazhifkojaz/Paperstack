"""Tests for LLM service: call_openrouter, _parse_highlights_json."""

import uuid

import pytest
from unittest.mock import AsyncMock, MagicMock
import httpx

from app.core.config import settings
from app.services.llm_service import (
    LLMService,
    OPENCODE_BASE_URL,
    _parse_highlights_json,
    _parse_synthesis_json,
    _parse_gaps_json,
    default_model_for,
    resolve_opencode_model,
    OPENCODE_SESSION_HEADER,
)
from app.services.exceptions import LLMProviderError, LLMRateLimitError


# --- _parse_highlights_json ---


class TestParseHighlightsJson:
    def test_valid_json_array(self):
        raw = (
            '[{"text": "finding", "page": 1, "category": "findings", "reason": "test"}]'
        )
        result = _parse_highlights_json(raw)
        assert len(result) == 1
        assert result[0]["text"] == "finding"

    def test_strips_markdown_fences(self):
        raw = '```json\n[{"text": "t", "page": 1, "category": "findings", "reason": "r"}]\n```'
        result = _parse_highlights_json(raw)
        assert len(result) == 1

    def test_invalid_json_raises(self):
        with pytest.raises(ValueError, match="Failed to parse"):
            _parse_highlights_json("not json at all")

    def test_non_array_raises(self):
        with pytest.raises(ValueError, match="Expected JSON array"):
            _parse_highlights_json('{"text": "oops"}')

    def test_missing_fields_get_defaults(self):
        raw = '[{"text": "partial"}]'
        result = _parse_highlights_json(raw)
        assert result[0]["page"] == 0
        assert result[0]["category"] == "unknown"
        assert result[0]["reason"] == ""


# --- call_openrouter ---


class TestCallOpenRouter:
    async def test_success_returns_content(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = {
            "choices": [{"message": {"content": "LLM response text"}}]
        }

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        svc = LLMService(http_client=mock_client)
        result = await svc.call_openrouter(
            "sys", "user", "test-key", model="openai/gpt-5.5"
        )
        assert result == "LLM response text"

        call_args = mock_client.post.call_args
        assert call_args[1]["json"]["model"] == "openai/gpt-5.5"

    async def test_error_response_raises_provider_error(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = {
            "error": {
                "message": "Provider returned error",
                "metadata": {"raw": '{"error":"context too long"}'},
            }
        }

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        svc = LLMService(http_client=mock_client)
        with pytest.raises(LLMProviderError, match="Provider returned error"):
            await svc.call_openrouter("sys", "user", "test-key", model="openai/gpt-5.5")

    async def test_http_429_raises_rate_limit(self):
        mock_response = MagicMock()
        mock_response.status_code = 429
        mock_response.raise_for_status = MagicMock(
            side_effect=httpx.HTTPStatusError(
                "429", request=MagicMock(), response=mock_response
            )
        )

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        svc = LLMService(http_client=mock_client)
        with pytest.raises(LLMRateLimitError):
            await svc.call_openrouter("sys", "user", "test-key", model="openai/gpt-5.5")

    async def test_http_500_raises_provider_error(self):
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.text = "Internal Server Error"
        mock_response.raise_for_status = MagicMock(
            side_effect=httpx.HTTPStatusError(
                "500", request=MagicMock(), response=mock_response
            )
        )

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        svc = LLMService(http_client=mock_client)
        with pytest.raises(LLMProviderError, match="500"):
            await svc.call_openrouter("sys", "user", "test-key", model="openai/gpt-5.5")

    async def test_no_client_raises_runtime_error(self):
        svc = LLMService(http_client=None)
        with pytest.raises(RuntimeError, match="shared HTTP client"):
            await svc.call_openrouter("sys", "user", "test-key", model="openai/gpt-5.5")

    async def test_timeout_raises_provider_error(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=httpx.TimeoutException("timeout"))

        svc = LLMService(http_client=mock_client)
        with pytest.raises(LLMProviderError, match="timed out"):
            await svc.call_openrouter("sys", "user", "test-key", model="openai/gpt-5.5")

    async def test_reasoning_400_retries_without_reasoning(self):
        import copy

        error_response = MagicMock()
        error_response.status_code = 400
        error_response.text = "Unsupported reasoning parameter"
        error_response.raise_for_status = MagicMock(
            side_effect=httpx.HTTPStatusError(
                "400", request=MagicMock(), response=error_response
            )
        )

        success_response = MagicMock()
        success_response.status_code = 200
        success_response.raise_for_status = MagicMock()
        success_response.json.return_value = {
            "choices": [{"message": {"content": "Fallback response"}}]
        }

        captured_payloads = []

        async def post_side_effect(*_args, **kwargs):
            captured_payloads.append(copy.deepcopy(kwargs["json"]))
            return error_response if len(captured_payloads) == 1 else success_response

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=post_side_effect)

        svc = LLMService(http_client=mock_client)
        result = await svc.call_openrouter(
            "sys", "user", "test-key", model="openai/gpt-5.5", reasoning_effort="medium"
        )

        assert result == "Fallback response"
        assert mock_client.post.call_count == 2
        first_payload = captured_payloads[0]
        second_payload = captured_payloads[1]
        assert first_payload["reasoning"] == {"effort": "medium"}
        assert "reasoning" not in second_payload


# --- _parse_synthesis_json ---


class TestParseSynthesisJson:
    def test_valid_json(self):
        raw = '{"synthesis": "narrative", "themes": [{"name": "T", "description": "d", "paper_indexes": [1, 2]}]}'
        data = _parse_synthesis_json(raw, paper_count=3)
        assert data["synthesis"] == "narrative"
        assert len(data["themes"]) == 1
        assert data["themes"][0]["paper_indexes"] == [1, 2]

    def test_fenced_json(self):
        raw = '```json\n{"synthesis": "fenced narrative"}\n```'
        data = _parse_synthesis_json(raw, paper_count=1)
        assert data["synthesis"] == "fenced narrative"
        assert data["themes"] == []

    def test_missing_synthesis_raises(self):
        with pytest.raises(ValueError, match="missing required"):
            _parse_synthesis_json('{"themes": []}', paper_count=1)

    def test_out_of_range_indexes_dropped(self):
        raw = (
            '{"synthesis": "x", "themes": [{"name": "T", "paper_indexes": [1, 5, 99]}]}'
        )
        data = _parse_synthesis_json(raw, paper_count=3)
        assert data["themes"][0]["paper_indexes"] == [1]

    def test_garbage_raises(self):
        with pytest.raises(ValueError, match="Failed to parse"):
            _parse_synthesis_json("not json at all", paper_count=1)

    def test_empty_synthesis_raises(self):
        with pytest.raises(ValueError):
            _parse_synthesis_json('{"synthesis": ""}', paper_count=1)


# --- _parse_gaps_json ---


class TestParseGapsJson:
    def test_valid_json(self):
        raw = (
            '{"contradictions": [{"title": "C", "description": "d", "paper_indexes": [1, 2]}],'
            ' "gaps": [{"title": "G", "description": "d", "paper_indexes": []}],'
            ' "lineages": [{"title": "L", "description": "d", "paper_indexes": [3]}]}'
        )
        data = _parse_gaps_json(raw, paper_count=3)
        assert len(data["contradictions"]) == 1
        assert data["contradictions"][0]["paper_indexes"] == [1, 2]
        assert len(data["gaps"]) == 1
        assert data["gaps"][0]["paper_indexes"] == []
        assert len(data["lineages"]) == 1
        assert data["lineages"][0]["paper_indexes"] == [3]

    def test_fenced_json(self):
        raw = '```json\n{"contradictions": [], "gaps": [], "lineages": []}\n```'
        data = _parse_gaps_json(raw, paper_count=1)
        assert data == {"contradictions": [], "gaps": [], "lineages": []}

    def test_out_of_range_indexes_dropped(self):
        raw = '{"contradictions": [{"title": "C", "paper_indexes": [0, 5]}]}'
        data = _parse_gaps_json(raw, paper_count=3)
        assert data["contradictions"][0]["paper_indexes"] == []

    def test_garbage_raises(self):
        with pytest.raises(ValueError, match="Failed to parse"):
            _parse_gaps_json("not json at all", paper_count=1)

    def test_missing_lists_default_empty(self):
        raw = '{"contradictions": [{"title": "C", "paper_indexes": [1]}]}'
        data = _parse_gaps_json(raw, paper_count=1)
        assert len(data["contradictions"]) == 1
        assert data["gaps"] == []
        assert data["lineages"] == []


# --- call_opencode / call_llm dispatch + fallback ---


class TestOpencodeSessionHeader:
    """OpenCode requires x-opencode-session on every request.

    From 2026-09-06 a request without it may be rejected, so these assert the
    header reaches the wire on every OpenCode path — including the fallback
    retry, where dropping it would break exactly the calls already in trouble.
    """

    async def test_non_streaming_call_sends_the_header(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=_ok_response("hi"))

        svc = LLMService(http_client=mock_client)
        await svc.call_opencode("sys", "user", "oc-key", session_id="conv-1")

        headers = mock_client.post.call_args[1]["headers"]
        assert headers[OPENCODE_SESSION_HEADER] == "conv-1"

    async def test_header_is_generated_when_no_session_is_given(self):
        """Callers with no conversation must still send a header — the
        parameter defaults rather than being required, so a forgotten thread
        cannot turn into a provider error."""
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=_ok_response("hi"))

        svc = LLMService(http_client=mock_client)
        await svc.call_opencode("sys", "user", "oc-key")

        headers = mock_client.post.call_args[1]["headers"]
        assert headers[OPENCODE_SESSION_HEADER]
        uuid.UUID(headers[OPENCODE_SESSION_HEADER])  # a well-formed id

    async def test_generated_ids_differ_between_one_shot_calls(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=_ok_response("hi"))
        svc = LLMService(http_client=mock_client)

        await svc.call_opencode("sys", "user", "oc-key")
        first = mock_client.post.call_args[1]["headers"][OPENCODE_SESSION_HEADER]
        await svc.call_opencode("sys", "user", "oc-key")
        second = mock_client.post.call_args[1]["headers"][OPENCODE_SESSION_HEADER]

        assert first != second

    async def test_fallback_retry_reuses_the_session(self, monkeypatch):
        """A fallback is a retry of one turn, not a new conversation."""
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "fallback-model")

        rate_limited = httpx.HTTPStatusError(
            "429", request=MagicMock(), response=MagicMock(status_code=429)
        )
        failing = MagicMock()
        failing.status_code = 429
        failing.raise_for_status = MagicMock(side_effect=rate_limited)

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=[failing, _ok_response("recovered")])

        svc = LLMService(http_client=mock_client)
        result = await svc.call_llm(
            "opencode", "sys", "user", "oc-key", session_id="conv-42"
        )

        assert result == "recovered"
        assert mock_client.post.call_count == 2
        sessions = [
            c[1]["headers"][OPENCODE_SESSION_HEADER]
            for c in mock_client.post.call_args_list
        ]
        assert sessions == ["conv-42", "conv-42"]

    async def test_tool_round_sends_the_header(self):
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status = MagicMock()
        resp.json.return_value = {
            "choices": [{"message": {"role": "assistant", "content": "done"}}]
        }
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=resp)

        svc = LLMService(http_client=mock_client)
        await svc.call_llm_with_tools(
            "opencode",
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
            tools=[],
            api_key="oc-key",
            session_id="conv-7",
        )

        headers = mock_client.post.call_args[1]["headers"]
        assert headers[OPENCODE_SESSION_HEADER] == "conv-7"

    async def test_openrouter_never_sends_the_header(self):
        """The header is an OpenCode protocol detail and has no meaning to
        OpenRouter; sending it there would be noise on someone else's API."""
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=_ok_response("hi"))

        svc = LLMService(http_client=mock_client)
        await svc.call_openrouter("sys", "user", "or-key", model="openai/gpt-5.5")

        headers = mock_client.post.call_args[1]["headers"]
        assert OPENCODE_SESSION_HEADER not in headers

    async def test_openrouter_tool_round_never_sends_the_header(self):
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status = MagicMock()
        resp.json.return_value = {
            "choices": [{"message": {"role": "assistant", "content": "done"}}]
        }
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=resp)

        svc = LLMService(http_client=mock_client)
        await svc.call_llm_with_tools(
            "openrouter",
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
            tools=[],
            api_key="or-key",
            model="openai/gpt-5.5",
        )

        headers = mock_client.post.call_args[1]["headers"]
        assert OPENCODE_SESSION_HEADER not in headers


def _ok_response(content: str) -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.raise_for_status = MagicMock()
    resp.json.return_value = {"choices": [{"message": {"content": content}}]}
    return resp


class TestCallOpencode:
    async def test_success_posts_to_opencode(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=_ok_response("OpenCode reply"))

        svc = LLMService(http_client=mock_client)
        result = await svc.call_opencode("sys", "user", "oc-key")

        assert result == "OpenCode reply"
        call_args = mock_client.post.call_args
        assert call_args[0][0] == f"{OPENCODE_BASE_URL}/chat/completions"
        assert call_args[1]["headers"]["Authorization"] == "Bearer oc-key"
        # The default is a branded id; what reaches the provider is its upstream.
        default_alias = default_model_for("opencode")
        _, default_upstream, _ = resolve_opencode_model(None)
        assert call_args[1]["json"]["model"] == default_upstream
        assert svc.last_model == default_upstream
        assert svc.last_model_alias == default_alias
        assert "reasoning" not in call_args[1]["json"]

    async def test_error_body_raises_provider_error(self):
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status = MagicMock()
        resp.json.return_value = {"error": {"message": "cap exhausted"}}
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=resp)

        svc = LLMService(http_client=mock_client)
        with pytest.raises(LLMProviderError, match="cap exhausted"):
            await svc.call_opencode("sys", "user", "oc-key")


class TestOpencodeAliasResolution:
    """Branded catalog ids in, provider ids on the wire.

    The provider has never heard of ``paper-fast``; sending it would 401. This
    is the boundary where the branding stops, so it is checked at every
    OpenCode entry point rather than trusted to one of them.
    """

    def test_resolver_splits_alias_from_upstream(self):
        alias, upstream, alias_used = resolve_opencode_model("paper-smart")
        assert (alias, upstream, alias_used) == (
            "paper-smart",
            "glm-5.3",
            "paper-smart",
        )

    def test_resolver_reports_no_alias_for_an_unmapped_id(self):
        # The fallback target has no catalog row, so there is nothing to
        # attribute the call to and nothing to price it by.
        alias, upstream, alias_used = resolve_opencode_model("ox-alpha-free")
        assert (alias, upstream, alias_used) == (
            "ox-alpha-free",
            "ox-alpha-free",
            None,
        )

    def test_resolver_fills_in_the_provider_default(self):
        alias, _, _ = resolve_opencode_model(None)
        assert alias == default_model_for("opencode")

    async def test_call_opencode_sends_the_upstream_id(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=_ok_response("hi"))
        svc = LLMService(http_client=mock_client)

        await svc.call_opencode("sys", "user", "oc-key", model="paper-smart")

        assert mock_client.post.call_args[1]["json"]["model"] == "glm-5.3"
        assert svc.last_model == "glm-5.3"
        assert svc.last_model_alias == "paper-smart"

    async def test_tool_round_sends_the_upstream_id(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=_tool_call_response(content="answer"))
        svc = LLMService(http_client=mock_client)

        await svc.call_llm_with_tools(
            "opencode",
            system_prompt="sys",
            messages=[],
            tools=[],
            api_key="key",
            model="paper-balanced",
        )

        assert mock_client.post.call_args[1]["json"]["model"] == "deepseek-v4-pro"
        assert svc.last_model == "deepseek-v4-pro"
        assert svc.last_model_alias == "paper-balanced"

    async def test_stream_sends_the_upstream_id(self):
        async def empty_stream():
            return
            yield  # pragma: no cover

        svc = LLMService(http_client=AsyncMock())
        svc._stream_openai_compatible = MagicMock(return_value=empty_stream())

        stream = svc.stream_opencode("sys", [], "key", model="paper-fast")
        [t async for t in stream]

        payload = svc._stream_openai_compatible.call_args[1]["payload"]
        assert payload["model"] == "deepseek-v4-flash"
        assert svc.last_model == "deepseek-v4-flash"
        assert svc.last_model_alias == "paper-fast"

    async def test_openrouter_never_carries_an_alias(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=_ok_response("hi"))
        svc = LLMService(http_client=mock_client)

        await svc.call_openrouter("sys", "user", "or-key", model="openai/gpt-5.5")

        assert svc.last_model == "openai/gpt-5.5"
        assert svc.last_model_alias is None


class TestCallLlmDispatch:
    async def test_openrouter_provider_routes_to_openrouter(self):
        svc = LLMService(http_client=AsyncMock())
        svc.call_openrouter = AsyncMock(return_value="or-reply")

        result = await svc.call_llm(
            "openrouter",
            "sys",
            "user",
            "key",
            model="openai/gpt-5.5",
            reasoning_effort="medium",
        )

        assert result == "or-reply"
        kwargs = svc.call_openrouter.await_args.kwargs
        assert kwargs["model"] == "openai/gpt-5.5"
        assert kwargs["reasoning_effort"] == "medium"

    async def test_opencode_provider_routes_to_opencode(self):
        svc = LLMService(http_client=AsyncMock())
        svc.call_opencode = AsyncMock(return_value="oc-reply")

        result = await svc.call_llm("opencode", "sys", "user", "key")

        assert result == "oc-reply"
        assert svc.call_opencode.await_args.kwargs["model"] == default_model_for(
            "opencode"
        )

    async def test_unknown_provider_raises(self):
        svc = LLMService(http_client=AsyncMock())
        with pytest.raises(ValueError, match="Unknown provider"):
            await svc.call_llm("gemini", "sys", "user", "key")

    async def test_rate_limit_falls_back_to_fallback_model(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "ox-alpha-free")
        svc = LLMService(http_client=AsyncMock())
        svc.call_opencode = AsyncMock(
            side_effect=[LLMRateLimitError("opencode"), "fallback reply"]
        )

        result = await svc.call_llm(
            "opencode", "sys", "user", "key", model="paper-balanced"
        )

        assert result == "fallback reply"
        assert svc.call_opencode.await_count == 2
        assert svc.call_opencode.await_args.kwargs["model"] == "ox-alpha-free"

    async def test_server_error_falls_back(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "ox-alpha-free")
        svc = LLMService(http_client=AsyncMock())
        svc.call_opencode = AsyncMock(
            side_effect=[LLMProviderError("opencode", 503, "down"), "fallback reply"]
        )

        result = await svc.call_llm("opencode", "sys", "user", "key")

        assert result == "fallback reply"
        assert svc.call_opencode.await_count == 2

    async def test_client_error_does_not_fall_back(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "ox-alpha-free")
        svc = LLMService(http_client=AsyncMock())
        svc.call_opencode = AsyncMock(
            side_effect=LLMProviderError("opencode", 400, "bad request")
        )

        with pytest.raises(LLMProviderError, match="bad request"):
            await svc.call_llm("opencode", "sys", "user", "key")
        assert svc.call_opencode.await_count == 1

    async def test_disabled_fallback_raises(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", None)
        svc = LLMService(http_client=AsyncMock())
        svc.call_opencode = AsyncMock(side_effect=LLMRateLimitError("opencode"))

        with pytest.raises(LLMRateLimitError):
            await svc.call_llm("opencode", "sys", "user", "key")
        assert svc.call_opencode.await_count == 1

    async def test_primary_equal_to_fallback_not_retried(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "ox-alpha-free")
        svc = LLMService(http_client=AsyncMock())
        svc.call_opencode = AsyncMock(side_effect=LLMRateLimitError("opencode"))

        with pytest.raises(LLMRateLimitError):
            await svc.call_llm("opencode", "sys", "user", "key", model="ox-alpha-free")
        assert svc.call_opencode.await_count == 1

    async def test_alias_resolving_to_the_fallback_is_not_retried(self, monkeypatch):
        """The guard compares upstreams, not the ids the caller passed.

        An admin who points a Paper* model at the fallback target makes the
        retry an identical request — one that would fail exactly the same way.
        """
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "ox-alpha-free")
        monkeypatch.setattr(
            "app.services.llm_service.config_service.upstream_model_for",
            lambda model_id: "ox-alpha-free",
        )
        svc = LLMService(http_client=AsyncMock())
        svc.call_opencode = AsyncMock(side_effect=LLMRateLimitError("opencode"))

        with pytest.raises(LLMRateLimitError):
            await svc.call_llm("opencode", "sys", "user", "key", model="paper-fast")
        assert svc.call_opencode.await_count == 1


class TestStreamLlm:
    async def test_opencode_stream_yields_tokens(self):
        async def fake_stream():
            yield "a"
            yield "b"

        svc = LLMService(http_client=AsyncMock())
        svc.stream_opencode = MagicMock(return_value=fake_stream())

        tokens = [t async for t in svc.stream_llm("opencode", "sys", [], "key")]

        assert tokens == ["a", "b"]
        assert svc.stream_opencode.call_args.kwargs["model"] == default_model_for(
            "opencode"
        )

    async def test_pre_token_failure_falls_back(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "ox-alpha-free")

        async def failing_stream():
            raise LLMRateLimitError("opencode")
            yield  # pragma: no cover

        async def fallback_stream():
            yield "fb"

        svc = LLMService(http_client=AsyncMock())
        svc.stream_opencode = MagicMock(
            side_effect=[failing_stream(), fallback_stream()]
        )

        tokens = [t async for t in svc.stream_llm("opencode", "sys", [], "key")]

        assert tokens == ["fb"]
        assert svc.stream_opencode.call_count == 2
        assert svc.stream_opencode.call_args.kwargs["model"] == "ox-alpha-free"

    async def test_mid_stream_failure_not_retried(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "ox-alpha-free")

        async def mid_fail_stream():
            yield "x"
            raise LLMProviderError("opencode", 500, "boom")

        svc = LLMService(http_client=AsyncMock())
        svc.stream_opencode = MagicMock(return_value=mid_fail_stream())

        received = []
        with pytest.raises(LLMProviderError, match="boom"):
            async for t in svc.stream_llm("opencode", "sys", [], "key"):
                received.append(t)

        assert received == ["x"]
        assert svc.stream_opencode.call_count == 1

    async def test_openrouter_stream_dispatch(self):
        async def fake_stream(*args, **kwargs):
            yield "or"

        svc = LLMService(http_client=AsyncMock())
        svc.stream_openrouter = fake_stream

        tokens = [
            t
            async for t in svc.stream_llm(
                "openrouter", "sys", [], "key", model="openai/gpt-5.5"
            )
        ]
        assert tokens == ["or"]

    async def test_unknown_provider_raises(self):
        svc = LLMService(http_client=AsyncMock())
        with pytest.raises(ValueError, match="Unknown provider"):
            async for _ in svc.stream_llm("gemini", "sys", [], "key"):
                pass


def _http_error(status_code: int) -> MagicMock:
    """A response whose raise_for_status raises (what _handle_http_error eats)."""
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = f"HTTP {status_code}"
    resp.raise_for_status = MagicMock(
        side_effect=httpx.HTTPStatusError(
            str(status_code), request=MagicMock(), response=resp
        )
    )
    return resp


def _tool_call_response(
    tool_calls: list[dict] | None = None,
    content: str | None = None,
    usage: dict | None = None,
) -> MagicMock:
    """An OpenAI-compatible non-streaming response carrying tool_calls."""
    message: dict = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    body: dict = {"choices": [{"message": message}]}
    if usage is not None:
        body["usage"] = usage
    resp = MagicMock()
    resp.status_code = 200
    resp.raise_for_status = MagicMock()
    resp.json.return_value = body
    return resp


def _fn_call(call_id: str, name: str, arguments: str) -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


class TestCallLlmWithTools:
    TOOLS = [
        {
            "type": "function",
            "function": {
                "name": "search_paper",
                "description": "search",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]

    async def test_tool_calls_parsed_with_dict_arguments(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(
            return_value=_tool_call_response(
                tool_calls=[
                    _fn_call("call-1", "search_paper", '{"query": "attention"}')
                ],
                usage={"prompt_tokens": 10, "completion_tokens": 5},
            )
        )
        svc = LLMService(http_client=mock_client)

        result = await svc.call_llm_with_tools(
            "openrouter",
            system_prompt="sys",
            messages=[{"role": "user", "content": "q"}],
            tools=self.TOOLS,
            api_key="key",
            model="qwen/qwen3.7-plus",
        )

        assert result.content is None
        assert len(result.tool_calls) == 1
        call = result.tool_calls[0]
        assert call.id == "call-1"
        assert call.name == "search_paper"
        assert call.arguments == {"query": "attention"}
        # raw_message echoes the provider's own tool_calls block (string args).
        assert result.raw_message["tool_calls"][0]["function"]["arguments"] == (
            '{"query": "attention"}'
        )
        assert svc.last_usage is not None
        assert svc.last_usage.input_tokens == 10
        assert svc.last_model == "qwen/qwen3.7-plus"

    async def test_payload_carries_tools_and_system_message(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(
            return_value=_tool_call_response(content="plain answer")
        )
        svc = LLMService(http_client=mock_client)

        await svc.call_llm_with_tools(
            "openrouter",
            system_prompt="agent sys",
            messages=[{"role": "user", "content": "q"}],
            tools=self.TOOLS,
            api_key="key",
            model="qwen/qwen3.7-plus",
        )

        body = mock_client.post.call_args[1]["json"]
        assert body["tools"] == self.TOOLS
        assert body["tool_choice"] == "auto"
        assert body["messages"][0] == {"role": "system", "content": "agent sys"}
        assert mock_client.post.call_args[0][0] == (
            "https://openrouter.ai/api/v1/chat/completions"
        )

    async def test_plain_content_without_tool_calls(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(
            return_value=_tool_call_response(content="final text")
        )
        svc = LLMService(http_client=mock_client)

        result = await svc.call_llm_with_tools(
            "opencode",
            system_prompt="sys",
            messages=[],
            tools=self.TOOLS,
            api_key="key",
            model="paper-smart",
        )

        assert result.content == "final text"
        assert result.tool_calls == []

    async def test_malformed_arguments_become_empty_dict(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(
            return_value=_tool_call_response(
                tool_calls=[_fn_call("call-1", "search_paper", "{not json")]
            )
        )
        svc = LLMService(http_client=mock_client)

        result = await svc.call_llm_with_tools(
            "opencode",
            system_prompt="sys",
            messages=[],
            tools=self.TOOLS,
            api_key="key",
        )

        assert result.tool_calls[0].arguments == {}

    async def test_error_body_raises_provider_error(self):
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status = MagicMock()
        resp.json.return_value = {"error": {"message": "tools unsupported"}}
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=resp)
        svc = LLMService(http_client=mock_client)

        with pytest.raises(LLMProviderError, match="tools unsupported"):
            await svc.call_llm_with_tools(
                "openrouter",
                system_prompt="sys",
                messages=[],
                tools=self.TOOLS,
                api_key="key",
                model="openai/gpt-5.5",
            )

    async def test_opencode_rate_limit_retries_on_fallback_model(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "ox-alpha-free")
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(
            side_effect=[
                _http_error(429),
                _tool_call_response(content="fallback answer"),
            ]
        )
        svc = LLMService(http_client=mock_client)

        result = await svc.call_llm_with_tools(
            "opencode",
            system_prompt="sys",
            messages=[],
            tools=self.TOOLS,
            api_key="key",
            model="paper-fast",
        )

        assert result.content == "fallback answer"
        assert svc.last_model == "ox-alpha-free"
        # The retry target has no catalog row, so nothing to attribute it to.
        assert svc.last_model_alias is None
        assert mock_client.post.await_count == 2
        first_body = mock_client.post.await_args_list[0][1]["json"]
        assert first_body["model"] == "deepseek-v4-flash"
        second_body = mock_client.post.call_args[1]["json"]
        assert second_body["model"] == "ox-alpha-free"

    async def test_opencode_client_error_does_not_fallback(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=[_http_error(400)])
        svc = LLMService(http_client=mock_client)

        with pytest.raises(LLMProviderError):
            await svc.call_llm_with_tools(
                "opencode",
                system_prompt="sys",
                messages=[],
                tools=self.TOOLS,
                api_key="key",
            )
        assert mock_client.post.await_count == 1

    async def test_openrouter_rate_limit_propagates_without_fallback(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=[_http_error(429)])
        svc = LLMService(http_client=mock_client)

        with pytest.raises(LLMRateLimitError):
            await svc.call_llm_with_tools(
                "openrouter",
                system_prompt="sys",
                messages=[],
                tools=self.TOOLS,
                api_key="key",
                model="openai/gpt-5.5",
            )
        assert mock_client.post.await_count == 1

    async def test_unknown_provider_raises(self):
        svc = LLMService(http_client=AsyncMock())
        with pytest.raises(ValueError, match="Unknown provider"):
            await svc.call_llm_with_tools(
                "gemini",
                system_prompt="sys",
                messages=[],
                tools=[],
                api_key="key",
            )
