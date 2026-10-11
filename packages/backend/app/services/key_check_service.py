"""Check a user's own API key with its provider before storing it.

A key that only fails on first use fails in the middle of a chat, with a
provider error the user didn't ask for. Checking on save turns that into a
plain sentence at the moment they pasted it. Both checks are free:

* **OpenRouter** has ``GET /api/v1/key``, which also reports the key's credit
  and whether it's on the free tier.
* **OpenCode** has no key endpoint. A chat request with no messages is
  authenticated and entitlement-checked before it's rejected as empty, so it
  tells a bad key (401) from a key without that plan (403) from a usable one
  (400), and spends nothing. The same key is tried against Go and Zen: one
  OpenCode key is account-wide, and the plans are what the account pays for.

That OpenCode behaviour is observed, not documented. If it ever changes, the
check errs towards accepting the key, and the first real call says otherwise.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Literal

import httpx

from app.services.llm_service import (
    OPENCODE_BASE_URL,
    OPENCODE_ZEN_BASE_URL,
    OPENROUTER_BASE_URL,
    _opencode_headers,
)

logger = logging.getLogger(__name__)

KeyProvider = Literal["openrouter", "opencode"]

_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
# A paid model both plans list. A key with no Zen balance is refused it, where
# Zen's free models might let it through and report a plan it doesn't have.
_PROBE_MODEL = "deepseek-v4-flash"
_OPENCODE_PLANS = (("go", OPENCODE_BASE_URL), ("zen", OPENCODE_ZEN_BASE_URL))


class KeyRejected(Exception):
    """The provider said no. The message is shown to the user as is."""


class KeyCheckUnavailable(Exception):
    """The provider couldn't be asked. Nothing is stored; the user retries."""


@dataclass
class KeyStatus:
    # OpenCode: the plans the key reaches, 'go' and/or 'zen'.
    plans: list[str] = field(default_factory=list)
    # OpenRouter: the key's own account state.
    is_free_tier: bool | None = None
    # Dollars left under the key's limit; None means no limit set.
    limit_remaining: float | None = None


async def check_openrouter(key: str, client: httpx.AsyncClient) -> KeyStatus:
    try:
        resp = await client.get(
            f"{OPENROUTER_BASE_URL}/key",
            headers={"Authorization": f"Bearer {key}"},
            timeout=_TIMEOUT,
        )
    except httpx.HTTPError as exc:
        raise KeyCheckUnavailable(
            "OpenRouter didn't answer, so the key wasn't checked. Try again."
        ) from exc
    if resp.status_code in (401, 403):
        raise KeyRejected(
            "OpenRouter didn't accept this key. Check you copied all of it."
        )
    if resp.status_code != 200:
        raise KeyCheckUnavailable(
            f"OpenRouter couldn't check the key (HTTP {resp.status_code}). Try again."
        )
    try:
        data = resp.json().get("data") or {}
    except (ValueError, AttributeError):
        data = {}
    remaining = data.get("limit_remaining")
    return KeyStatus(
        is_free_tier=data.get("is_free_tier"),
        limit_remaining=float(remaining)
        if isinstance(remaining, (int, float))
        else None,
    )


async def check_opencode(key: str, client: httpx.AsyncClient) -> KeyStatus:
    plans: list[str] = []
    for plan, base_url in _OPENCODE_PLANS:
        try:
            resp = await client.post(
                f"{base_url}/chat/completions",
                headers=_opencode_headers(key, None),
                json={"model": _PROBE_MODEL, "messages": []},
                timeout=_TIMEOUT,
            )
        except httpx.HTTPError as exc:
            raise KeyCheckUnavailable(
                "OpenCode didn't answer, so the key wasn't checked. Try again."
            ) from exc
        if resp.status_code == 401:
            raise KeyRejected(
                "OpenCode didn't accept this key. Check you copied all of it."
            )
        if resp.status_code == 403:
            continue
        if resp.status_code >= 500 or resp.status_code == 429:
            raise KeyCheckUnavailable(
                f"OpenCode couldn't check the key (HTTP {resp.status_code}). Try again."
            )
        plans.append(plan)
    if not plans:
        raise KeyRejected(
            "This OpenCode key has no Go plan or Zen balance. "
            "Subscribe to Go or add Zen credit, then connect it again."
        )
    return KeyStatus(plans=plans)


async def check_key(
    provider: KeyProvider, key: str, client: httpx.AsyncClient
) -> KeyStatus:
    if provider == "openrouter":
        return await check_openrouter(key, client)
    return await check_opencode(key, client)
