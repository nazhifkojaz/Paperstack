"""Live smoke test for the OpenCode Go provider (plan Task 0.1).

Exercises the real LLMService transport against the live Zen/Go endpoint:
model listing, non-streaming call, streaming call, the fallback model, and
the error shape for a bogus model id. Requires OPENCODE_API_KEY in .env.

Run from packages/backend:
    .venv/bin/python scripts/smoke_opencode.py
"""

import asyncio
import sys

import httpx

from app.core.config import settings
from app.services.config_service import config_service
from app.services.llm_service import (
    OPENCODE_BASE_URL,
    LLMService,
    default_model_for,
)
from app.services.exceptions import LLMProviderError, LLMRateLimitError

SYSTEM = "You are a terse assistant."
PROMPT = "Reply with exactly: OK"


def report(name: str, ok: bool, detail: str = "") -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""))
    return ok


async def main() -> int:
    if not settings.OPENCODE_API_KEY:
        print("FAIL  OPENCODE_API_KEY is not set in .env")
        return 1

    failures = 0
    async with httpx.AsyncClient(timeout=60.0) as client:
        svc = LLMService(http_client=client)

        # 1. Model listing (informational — endpoint may not exist)
        try:
            resp = await client.get(
                f"{OPENCODE_BASE_URL}/models",
                headers={"Authorization": f"Bearer {settings.OPENCODE_API_KEY}"},
            )
            if resp.status_code == 200:
                ids = {m.get("id") for m in resp.json().get("data", [])}
                missing = config_service.opencode_model_ids() - ids
                report(
                    "GET /models",
                    not missing,
                    f"{len(ids)} models served; catalog missing from API: "
                    f"{sorted(missing) or 'none'}",
                )
                if missing:
                    print(f"      served ids: {sorted(ids)}")
            else:
                report("GET /models", True, f"skipped (HTTP {resp.status_code})")
        except Exception as exc:
            report("GET /models", True, f"skipped ({exc})")

        # 2. Non-streaming call through the real dispatcher (default model)
        try:
            text = await svc.call_llm(
                "opencode", SYSTEM, PROMPT, settings.OPENCODE_API_KEY
            )
            failures += not report(
                f"call_llm default ({default_model_for('opencode')})",
                bool(text.strip()),
                repr(text.strip()[:60]),
            )
        except Exception as exc:
            failures += 1
            report(
                f"call_llm default ({default_model_for('opencode')})", False, repr(exc)
            )

        # 3. Streaming call through the real dispatcher
        try:
            tokens = []
            async for tok in svc.stream_llm(
                "opencode",
                SYSTEM,
                [{"role": "user", "content": PROMPT}],
                settings.OPENCODE_API_KEY,
            ):
                tokens.append(tok)
                if len(tokens) >= 50:
                    break
            failures += not report(
                "stream_llm default",
                bool(tokens),
                f"{len(tokens)} chunks: {''.join(tokens)[:60]!r}",
            )
        except Exception as exc:
            failures += 1
            report("stream_llm default", False, repr(exc))

        # 4. Fallback model reachable
        fb = settings.OPENCODE_FALLBACK_MODEL
        if fb:
            try:
                text = await svc.call_opencode(
                    SYSTEM, PROMPT, settings.OPENCODE_API_KEY, model=fb
                )
                failures += not report(
                    f"fallback model ({fb})",
                    bool(text.strip()),
                    repr(text.strip()[:60]),
                )
            except Exception as exc:
                failures += 1
                report(f"fallback model ({fb})", False, repr(exc))

        # 5. Bogus model — document the error shape our handler sees
        try:
            await svc.call_opencode(
                SYSTEM, PROMPT, settings.OPENCODE_API_KEY, model="no-such-model"
            )
            failures += 1
            report("bogus model rejected", False, "unexpectedly succeeded")
        except (LLMProviderError, LLMRateLimitError) as exc:
            status = getattr(exc, "status_code", "n/a")
            report("bogus model rejected", True, f"status={status} {exc}")
        except Exception as exc:
            failures += 1
            report("bogus model rejected", False, f"unhandled type: {exc!r}")

    print(f"\n{'SMOKE OK' if failures == 0 else f'{failures} FAILURE(S)'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
