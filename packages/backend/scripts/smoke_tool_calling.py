"""Live smoke test for native tool-calling support across the model catalog.

One two-round tool-calling round-trip per catalog model against its provider:
round 1 offers a tool and must get a well-formed tool_call back; round 2 feeds
the tool result and must get a final text answer. Output is the recommended
``supports_tools`` seed for ``llm_models`` (agent harness, plan Task 0).

Branded catalog ids (``paper-fast`` and friends) are probed on the upstream
model they resolve to — the provider has never heard of the alias — but the
verdict is reported and seeded against the catalog id, which is what
``supports_tools`` is keyed by.

Claude (``--provider anthropic``) is probed through LLMService's own Claude
methods rather than raw HTTP, so the run also exercises the request builder and
the history adapter — the code the silent fallback would otherwise hide. They
are called directly, never through the dispatcher: a broken Claude path must
FAIL here, not quietly answer from OpenCode. Besides the two tool rounds it
checks a one-shot call, a stream, and a third round after a blanked tool
output (the agent loop's context guard), which only passes if the
thinking-binding beta is enabled for the account. ``--model`` may name a raw
Claude id that has no catalog row yet, so the probe can run before /admin
re-points anything.

OpenCode models are probed through LLMService's OpenCode layer, again called
directly rather than through the dispatcher, so the run speaks whichever wire
format the model needs (Chat Completions, Anthropic Messages or OpenAI
Responses), detecting it on the way when it isn't known. Each gets the same
checks as Claude: two tool rounds, an edited-history round, a one-shot and a
stream; the verdict names the format it was served in.

A format detected here is saved to ``upstream_model_formats`` in the database
the app is configured for, exactly as the app would save it on first use. So
running the probe on a model OpenCode just added pre-warms it: the admin
picker shows its format, and no user's first request pays for detecting it.
Run inside the api container, that is the production database.

OpenRouter has no catalog rows: users pick its models straight from its list.
``--provider openrouter --model <id>`` probes a raw OpenRouter id, and
``--provider opencode --model <id>`` does the same for an OpenCode id the
catalog doesn't carry, e.g. one a user might pick on their own Go key
(``grok-4.7`` over Responses, ``claude-haiku-5-5`` over Messages).

Requires OPENCODE_API_KEY, OPENROUTER_API_KEY and/or ANTHROPIC_API_KEY in
.env. Mirrors smoke_opencode.py: keys and provider flakiness stay out of CI.

Run from packages/backend:
    uv run python scripts/smoke_tool_calling.py                # full catalog
    uv run python scripts/smoke_tool_calling.py --provider opencode
    uv run python scripts/smoke_tool_calling.py --model paper-fast --model paper-smart
    uv run python scripts/smoke_tool_calling.py --provider anthropic \
        --model claude-haiku-5-5 --model claude-sonnet-5-5
    uv run python scripts/smoke_tool_calling.py --provider opencode \
        --model grok-4.7 --model claude-haiku-5-5
    uv run python scripts/smoke_tool_calling.py --provider openrouter \
        --model openai/gpt-5.5
"""

import argparse
import asyncio
import json
import sys

import httpx

from app.core.config import settings
from app.services.config_service import config_service
from app.services.llm_service import (
    OPENROUTER_BASE_URL,
    AppModelRoute,
    LLMService,
    resolve_app_model,
)
from app.services.model_formats import model_formats

# The rollout targets, probed when no catalog row is on Claude yet.
DEFAULT_CLAUDE_MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5")

SYSTEM = "You are a terse assistant with access to tools."
PROMPT = "What's the weather in Paris right now? Use the tool to find out."

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get the current weather for a city.",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "City name"},
                },
                "required": ["city"],
            },
        },
    }
]

TOOL_RESULT = '{"temperature_c": 18, "condition": "clear", "wind_kph": 12}'


async def load_live_catalog() -> None:
    """Point the probe at the catalog the app is actually serving.

    The model list and every ``upstream_model`` mapping are editable from
    /admin at runtime. ``config_service`` is a process singleton that starts
    empty, so without this refresh it answers from ``app.constants.models`` —
    and re-pointing paper-smart in the console, then re-running this script
    exactly as AGENTS.md instructs, would probe the model the app just stopped
    sending and seed supports_tools from the wrong verdict.
    """
    try:
        from app.db.engine import SessionLocal

        async with SessionLocal() as db:
            await config_service.refresh(db)
            # What the app already knows, so a known format isn't re-detected,
            # and where a newly learned one is written.
            await model_formats.refresh(db)
        model_formats.configure(SessionLocal)
    except Exception as exc:
        print(f"WARN  could not reach the database: {exc.__class__.__name__}: {exc}")
        print("      formats detected in this run will NOT be saved.")
    if config_service.catalog_source != "database":
        print(
            "WARN  probing the built-in fallback catalog — an upstream_model "
            "re-pointed\n      in /admin is NOT reflected in these results."
        )


def report(name: str, ok: bool, detail: str = "") -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""))
    return ok


def _extract_tool_call(data: dict) -> tuple[dict | None, str]:
    """Pull the first well-formed tool call out of a completion response.

    Returns (assistant_message, error). The assistant message is returned as
    the raw dict so round 2 can echo it verbatim — providers validate the
    tool_calls block they emitted.
    """
    try:
        message = data["choices"][0]["message"]
    except (KeyError, IndexError):
        return None, f"malformed response: {str(data)[:120]}"
    if "error" in data:
        return None, f"error body: {str(data['error'])[:120]}"
    calls = message.get("tool_calls") or []
    for call in calls:
        fn = call.get("function") or {}
        args_raw = fn.get("arguments", "{}")
        try:
            args = json.loads(args_raw) if args_raw else {}
        except json.JSONDecodeError:
            return None, f"tool_call arguments not JSON: {args_raw[:60]!r}"
        if not call.get("id") or not fn.get("name") or not isinstance(args, dict):
            return None, f"malformed tool_call: {str(call)[:120]}"
        return message, ""
    return None, ""


async def probe_model(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    api_key: str,
    model: str,
    provider_name: str,
) -> tuple[bool, str]:
    """Two-round native tool-calling round trip. Returns (ok, detail)."""
    url = f"{base_url}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"}
    # Explicit max_tokens: without it OpenRouter applies provider defaults as
    # high as 65536, which 402s against a small credit balance.
    base_payload = {
        "model": model,
        "temperature": 0.0,
        "tools": TOOLS,
        "max_tokens": 300,
    }

    messages: list[dict] = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": PROMPT},
    ]

    # Round 1: the model must emit a tool call.
    payload = {**base_payload, "messages": messages, "tool_choice": "auto"}
    try:
        resp = await client.post(url, headers=headers, json=payload)
    except httpx.HTTPError as exc:
        return False, f"round 1 transport error: {exc}"
    if resp.status_code != 200:
        return False, f"round 1 HTTP {resp.status_code}: {resp.text[:120]}"
    data = resp.json()
    if "error" in data:
        return False, f"round 1 error body: {str(data['error'])[:120]}"
    message, err = _extract_tool_call(data)
    if message is None:
        if err:
            return False, f"round 1 {err}"
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content")
        return False, f"no tool_call emitted (content: {str(text)[:60]!r})"
    call = message["tool_calls"][0]

    # Round 2: feed the tool result, expect a final text answer.
    messages = messages + [
        message,
        {"role": "tool", "tool_call_id": call["id"], "content": TOOL_RESULT},
    ]
    payload = {**base_payload, "messages": messages}
    try:
        resp = await client.post(url, headers=headers, json=payload)
    except httpx.HTTPError as exc:
        return False, f"round 2 transport error: {exc}"
    if resp.status_code != 200:
        return False, f"round 2 HTTP {resp.status_code}: {resp.text[:120]}"
    data = resp.json()
    if "error" in data:
        return False, f"round 2 error body: {str(data['error'])[:120]}"
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError):
        return False, f"round 2 malformed: {str(data)[:120]}"
    if not (isinstance(text, str) and text.strip()):
        again = data["choices"][0]["message"].get("tool_calls")
        if again:
            return False, "round 2 re-emitted tool_calls instead of answering"
        return False, "round 2 returned empty content"

    fn = call["function"]
    return (
        True,
        f"called {fn['name']}({fn['arguments']}), answered: {text.strip()[:50]!r}",
    )


async def probe_anthropic(route: AppModelRoute) -> tuple[bool, str]:
    """Every Claude request shape the app sends. Returns (ok, detail)."""
    svc = LLMService()

    async def tool_round(messages: list[dict]):
        return await svc._call_anthropic_with_tools(
            system_prompt=SYSTEM, messages=messages, tools=TOOLS, route=route
        )

    async def one_shot(prompt: str) -> str:
        return await svc.call_anthropic(SYSTEM, prompt, route)

    def stream(messages: list[dict]):
        return svc.stream_anthropic(SYSTEM, messages, route)

    ok, detail = await probe_every_shape(tool_round, one_shot, stream)
    return ok, f"{detail} (served by {svc.last_model})" if ok else detail


async def probe_opencode(
    client: httpx.AsyncClient, api_key: str, upstream: str
) -> tuple[bool, str]:
    """Every request shape the app sends to an OpenCode model, in its format."""
    svc = LLMService(http_client=client)
    session = f"smoke-{upstream}"

    async def tool_round(messages: list[dict]):
        return await svc._opencode_tool_round(
            "opencode",
            upstream,
            None,
            system_prompt=SYSTEM,
            messages=messages,
            tools=TOOLS,
            api_key=api_key,
            session_id=session,
        )

    async def one_shot(prompt: str) -> str:
        return await svc._call_opencode_at(
            "opencode", upstream, None, SYSTEM, prompt, api_key, session
        )

    def stream(messages: list[dict]):
        return svc._stream_opencode_at(
            "opencode", upstream, None, SYSTEM, messages, api_key, session
        )

    ok, detail = await probe_every_shape(tool_round, one_shot, stream)
    fmt = model_formats.format_for("opencode-go", upstream)
    return ok, f"[{fmt}] {detail}"


async def probe_every_shape(tool_round, one_shot, stream) -> tuple[bool, str]:
    """Two tool rounds, an edited-history round, a one-shot and a stream."""
    messages: list[dict] = [{"role": "user", "content": PROMPT}]

    async def guarded_round(label: str):
        try:
            return await tool_round(messages), ""
        except Exception as exc:
            return None, f"{label} {exc.__class__.__name__}: {str(exc)[:160]}"

    first, err = await guarded_round("round 1")
    if first is None:
        return False, err
    if not first.tool_calls:
        return False, f"no tool_call emitted (content: {str(first.content)[:60]!r})"
    call = first.tool_calls[0]
    messages += [
        first.raw_message,
        {"role": "tool", "tool_call_id": call.id, "content": TOOL_RESULT},
    ]

    second, err = await guarded_round("round 2")
    if second is None:
        return False, err
    if second.tool_calls:
        return False, "round 2 re-emitted tool_calls instead of answering"
    if not (second.content or "").strip():
        return False, "round 2 returned empty content"

    # Round 3 after an in-place history edit, the way the agent loop blanks old
    # tool outputs. On Claude direct, without drop_block this is a 400 on new
    # accounts; elsewhere it proves replayed native turns survive the edit.
    messages[2]["content"] = "[older tool output omitted]"
    messages += [
        second.raw_message,
        {"role": "user", "content": "Thanks. In one word: is that warm?"},
    ]
    third, err = await guarded_round("round 3 (edited history)")
    if third is None:
        return False, err

    ping = "Reply with the single word: ready"
    try:
        answered = await one_shot(ping)
        streamed = "".join(
            [token async for token in stream([{"role": "user", "content": ping}])]
        )
    except Exception as exc:
        return False, f"one-shot/stream {exc.__class__.__name__}: {str(exc)[:160]}"
    if not answered.strip() or not streamed.strip():
        return False, "one-shot or stream returned no text"

    return (
        True,
        f"called {call.name}({json.dumps(call.arguments)}), answered: "
        f"{second.content.strip()[:40]!r}; edited-history round, one-shot and "
        "stream ok",
    )


def claude_routes(model_filter: list[str]) -> list[AppModelRoute]:
    """Catalog rows on Claude, plus any --model that names a raw Claude id."""
    catalog_ids = {str(m["id"]) for m in config_service.models()}
    rows = [
        resolve_app_model(str(m["id"]))
        for m in config_service.models()
        if m.get("provider") == "anthropic"
        and (not model_filter or str(m["id"]) in model_filter)
    ]
    raw = [m for m in model_filter if m not in catalog_ids]
    if not model_filter and not rows:
        print("      (no catalog row is on Claude yet; probing the rollout targets)")
        raw = list(DEFAULT_CLAUDE_MODELS)
    rows += [
        AppModelRoute(
            alias=m, provider="anthropic", upstream=m, alias_used=None, fallback=None
        )
        for m in raw
    ]
    return rows


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=["opencode", "openrouter", "anthropic"])
    parser.add_argument(
        "--model", action="append", default=[], help="limit to these model ids"
    )
    args = parser.parse_args()

    await load_live_catalog()

    keys = {
        "opencode": settings.OPENCODE_API_KEY,
        "openrouter": settings.OPENROUTER_API_KEY,
        "anthropic": settings.ANTHROPIC_API_KEY,
    }

    providers = (
        [args.provider]
        if args.provider
        else ["opencode"] + (["anthropic"] if keys["anthropic"] else [])
    )
    missing_key = [p for p in providers if not keys[p]]
    if missing_key:
        print(f"FAIL  no API key for: {', '.join(missing_key)} (set in .env)")
        return 1

    known_before = model_formats.all()
    results: dict[str, bool] = {}
    async with httpx.AsyncClient(timeout=90.0) as client:
        for provider in providers:
            if provider == "anthropic":
                for route in claude_routes(args.model):
                    ok, detail = await probe_anthropic(route)
                    results[route.alias] = ok
                    shown = (
                        f"{route.alias} -> {route.upstream}"
                        if route.upstream != route.alias
                        else route.alias
                    )
                    report(f"{provider:11s} {shown}", ok, detail)
                continue
            models = [
                str(m["id"])
                for m in config_service.models()
                if m.get("provider") == provider
                and (not args.model or str(m["id"]) in args.model)
            ]
            # Ids the catalog doesn't carry are probed raw, on the provider
            # asked for: what a user would send on their own key.
            catalog_ids = {str(m["id"]) for m in config_service.models()}
            if args.provider == provider:
                models += [m for m in args.model if m not in catalog_ids]
            if args.model and not models:
                print(f"      (no models match --model for {provider})")
            for model_id in models:
                upstream = config_service.upstream_model_for(model_id)
                if provider == "opencode":
                    ok, detail = await probe_opencode(client, keys[provider], upstream)
                else:
                    ok, detail = await probe_model(
                        client,
                        base_url=OPENROUTER_BASE_URL,
                        api_key=keys[provider],
                        model=upstream,
                        provider_name=provider,
                    )
                results[model_id] = ok
                shown = (
                    f"{model_id} -> {upstream}" if upstream != model_id else model_id
                )
                report(f"{provider:11s} {shown}", ok, detail)

    await model_formats.flush()
    learned = {
        f"{source}/{model}": fmt
        for (source, model), fmt in model_formats.all().items()
        if known_before.get((source, model)) != fmt
    }
    if learned:
        where = "saved" if model_formats.persists else "NOT saved (no database)"
        print(f"\nFormats detected and {where}:")
        for key, fmt in learned.items():
            print(f"    {key}: {fmt}")

    if not results:
        print("No models probed.")
        return 1

    print("\nRecommended supports_tools seed:")
    for model_id, ok in results.items():
        print(f"    {model_id}: {'true' if ok else 'false'}")
    failures = sum(1 for ok in results.values() if not ok)
    print(f"\n{'SMOKE OK' if failures == 0 else f'{failures} FAILURE(S)'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
