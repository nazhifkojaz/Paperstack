"""Tests for free wire-format detection against OpenCode.

Pinned here: probes are empty and capped at zero output (so nothing runs), a
format is accepted on any answer but ModelProtocolUnsupported, a key or plan
problem decides nothing, and a burst of first requests probes once.
"""

import asyncio
import json

import httpx
import pytest
import respx

from app.services.format_detection import detect_format
from app.services.model_formats import model_formats

BASE = "https://opencode.ai/zen/go/v1"
HEADERS = {"Authorization": "Bearer k", "x-api-key": "k"}
REFUSED = httpx.Response(
    400,
    json={
        "type": "error",
        "error": {"type": "ModelProtocolUnsupported", "message": "no"},
    },
)
INVALID = httpx.Response(
    400, json={"error": {"type": "invalid_request_error", "message": "empty"}}
)


@pytest.fixture(autouse=True)
def _clean():
    model_formats.reset()
    yield
    model_formats.reset()


async def _detect(client, model="gpt-6-luna", provider="opencode", ruled_out=("chat",)):
    return await detect_format(
        client,
        provider=provider,
        model=model,
        base_url=BASE,
        headers=HEADERS,
        ruled_out=frozenset(ruled_out),
    )


@pytest.mark.asyncio
async def test_the_first_accepted_format_is_learned():
    with respx.mock:
        messages = respx.post(f"{BASE}/messages").mock(return_value=REFUSED)
        responses = respx.post(f"{BASE}/responses").mock(return_value=INVALID)
        chat = respx.post(f"{BASE}/chat/completions")
        async with httpx.AsyncClient() as client:
            found = await _detect(client)

    assert found == "responses"
    assert model_formats.format_for("opencode-go", "gpt-6-luna") == "responses"
    assert not chat.called  # ruled out: just refused
    # Empty, and capped at zero output: a format the model has never runs.
    assert json.loads(messages.calls[0].request.content) == {
        "model": "gpt-6-luna",
        "messages": [],
        "max_tokens": 0,
    }
    assert json.loads(responses.calls[0].request.content) == {
        "model": "gpt-6-luna",
        "input": [],
        "max_output_tokens": 0,
    }
    assert messages.calls[0].request.headers["x-api-key"] == "k"


@pytest.mark.asyncio
async def test_a_non_standard_error_body_still_means_accepted():
    # Grok answers a zero-limit probe with {"model": ..., "error": "<string>"}.
    odd = httpx.Response(
        400, json={"model": "grok-4.7", "error": "max_tokens must be > 0"}
    )
    with respx.mock:
        respx.post(f"{BASE}/messages").mock(return_value=REFUSED)
        respx.post(f"{BASE}/responses").mock(return_value=odd)
        async with httpx.AsyncClient() as client:
            assert await _detect(client, model="grok-4.7") == "responses"


@pytest.mark.asyncio
async def test_refused_everywhere_is_learned_as_none():
    with respx.mock:
        respx.post(f"{BASE}/messages").mock(return_value=REFUSED)
        respx.post(f"{BASE}/responses").mock(return_value=REFUSED)
        async with httpx.AsyncClient() as client:
            found = await _detect(client, model="gemini-3.8-flash")

    assert found == "none"
    assert model_formats.is_unsupported("opencode-go", "gemini-3.8-flash")


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.asyncio
async def test_a_key_or_plan_problem_decides_nothing(status):
    with respx.mock:
        respx.post(f"{BASE}/messages").mock(return_value=httpx.Response(status))
        async with httpx.AsyncClient() as client:
            assert await _detect(client) is None
    assert model_formats.all() == {}


@pytest.mark.asyncio
async def test_an_unreachable_provider_decides_nothing():
    with respx.mock:
        respx.post(f"{BASE}/messages").mock(side_effect=httpx.ConnectError("down"))
        async with httpx.AsyncClient() as client:
            assert await _detect(client) is None
    assert model_formats.all() == {}


@pytest.mark.asyncio
async def test_a_learned_format_is_retried_from_chat_when_it_is_refused():
    # OpenCode moved a model: the stored format refuses, chat now answers.
    model_formats.record("opencode", "minimax-m3", "messages")
    with respx.mock:
        respx.post(f"{BASE}/chat/completions").mock(return_value=INVALID)
        async with httpx.AsyncClient() as client:
            found = await _detect(client, model="minimax-m3", ruled_out=("messages",))

    assert found == "chat"
    # Chat is the default, so nothing is kept for it.
    assert model_formats.all() == {}


@pytest.mark.asyncio
async def test_a_burst_of_first_requests_probes_once():
    with respx.mock:
        messages = respx.post(f"{BASE}/messages").mock(return_value=REFUSED)
        respx.post(f"{BASE}/responses").mock(return_value=INVALID)
        async with httpx.AsyncClient() as client:
            found = await asyncio.gather(*(_detect(client) for _ in range(5)))

    assert found == ["responses"] * 5
    assert messages.call_count == 1


@pytest.mark.asyncio
async def test_only_opencode_is_probed():
    async with httpx.AsyncClient() as client:
        assert await _detect(client, provider="openrouter") is None
