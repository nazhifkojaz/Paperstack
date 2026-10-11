"""What each provider says it serves, for the admin console's model pickers.

The console used to take upstream ids as free text, so a typo or a retired
model surfaced only when requests started falling back. Every provider
publishes its own list; this module fetches it and caches it for a few
minutes.

A listing says what exists, not what our key may use. OpenCode lists kimi-k3,
which this plan gets 403 on, and a listed model may still fail the tool loop.
``scripts/smoke_tool_calling.py`` stays the gate for ``supports_tools``.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

import anthropic
import httpx

from app.core.anthropic_client import get_anthropic_client
from app.core.config import settings
from app.services.llm_service import (
    OPENCODE_BASE_URL,
    OPENROUTER_BASE_URL,
    _opencode_headers,
)

logger = logging.getLogger(__name__)

UpstreamProvider = Literal["opencode", "anthropic", "openrouter"]

# Long enough that opening the console repeatedly costs nothing, short enough
# that a model a provider added this morning shows up without a restart.
CACHE_TTL_SECONDS = 600.0
# A listing is one small GET. The shared client's read timeout is sized for
# streaming replies and would hold the console for two minutes on a hang.
_FETCH_TIMEOUT = httpx.Timeout(15.0, connect=5.0)


@dataclass(frozen=True)
class UpstreamModel:
    id: str
    name: str | None = None
    # The provider has announced a retirement date for it.
    deprecated: bool = False


@dataclass(frozen=True)
class UpstreamListing:
    models: list[UpstreamModel]
    # Why ``models`` is empty, in words an operator can act on.
    error: str | None = None


class UpstreamFetchError(Exception):
    """A listing could not be fetched; the message is shown in the console."""


_cache: dict[str, tuple[float, list[UpstreamModel]]] = {}


def reset_cache() -> None:
    _cache.clear()


def _json_data(resp: httpx.Response, who: str) -> list[dict[str, Any]]:
    if resp.status_code != 200:
        raise UpstreamFetchError(f"{who} returned HTTP {resp.status_code}.")
    try:
        data = resp.json().get("data")
    except (ValueError, AttributeError) as exc:
        raise UpstreamFetchError(f"{who} returned a list this app can't read.") from exc
    if not isinstance(data, list):
        raise UpstreamFetchError(f"{who} returned a list this app can't read.")
    return [m for m in data if isinstance(m, dict) and m.get("id")]


async def _fetch_opencode(client: httpx.AsyncClient) -> list[UpstreamModel]:
    if not settings.OPENCODE_API_KEY:
        raise UpstreamFetchError("OPENCODE_API_KEY isn't set on the server.")
    try:
        resp = await client.get(
            f"{OPENCODE_BASE_URL}/models",
            headers=_opencode_headers(settings.OPENCODE_API_KEY, None),
            timeout=_FETCH_TIMEOUT,
        )
    except httpx.HTTPError as exc:
        raise UpstreamFetchError(
            f"OpenCode didn't answer ({type(exc).__name__})."
        ) from exc
    return [UpstreamModel(id=m["id"]) for m in _json_data(resp, "OpenCode")]


async def _fetch_anthropic(_client: httpx.AsyncClient) -> list[UpstreamModel]:
    # The SDK runs on httpx2 and brings its own client; see anthropic_client.py.
    client = get_anthropic_client()
    if client is None:
        raise UpstreamFetchError("ANTHROPIC_API_KEY isn't set on the server.")
    try:
        models = [m async for m in client.models.list(limit=100)]
    except anthropic.APIStatusError as exc:
        raise UpstreamFetchError(
            f"Claude's API returned HTTP {exc.status_code}."
        ) from exc
    except anthropic.APIError as exc:
        raise UpstreamFetchError(
            f"Claude's API didn't answer ({type(exc).__name__})."
        ) from exc
    return [
        UpstreamModel(
            id=m.id,
            name=m.display_name,
            deprecated=getattr(m, "lifecycle", None) not in (None, "active")
            or getattr(m, "deprecated_at", None) is not None,
        )
        for m in models
    ]


async def _fetch_openrouter(client: httpx.AsyncClient) -> list[UpstreamModel]:
    # Public endpoint: BYOK rows are paid with users' keys, so ours isn't sent.
    try:
        resp = await client.get(f"{OPENROUTER_BASE_URL}/models", timeout=_FETCH_TIMEOUT)
    except httpx.HTTPError as exc:
        raise UpstreamFetchError(
            f"OpenRouter didn't answer ({type(exc).__name__})."
        ) from exc
    return [
        UpstreamModel(
            id=m["id"],
            name=m.get("name"),
            deprecated=bool(m.get("expiration_date")),
        )
        for m in _json_data(resp, "OpenRouter")
    ]


_FETCHERS: dict[str, Callable[[httpx.AsyncClient], Awaitable[list[UpstreamModel]]]] = {
    "opencode": _fetch_opencode,
    "anthropic": _fetch_anthropic,
    "openrouter": _fetch_openrouter,
}


async def list_upstream_models(
    provider: UpstreamProvider,
    client: httpx.AsyncClient,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> UpstreamListing:
    """The provider's model list, from cache when it is fresh.

    A failed refresh serves the last good list rather than an empty one: the
    ids it holds were real a few minutes ago, which beats making the operator
    type from memory.
    """
    cached = _cache.get(provider)
    if cached is not None and clock() - cached[0] < CACHE_TTL_SECONDS:
        return UpstreamListing(cached[1])
    try:
        models = await _FETCHERS[provider](client)
    except UpstreamFetchError as exc:
        if cached is not None:
            logger.warning("Refreshing the %s model list failed: %s", provider, exc)
            return UpstreamListing(cached[1])
        return UpstreamListing([], str(exc))
    _cache[provider] = (clock(), models)
    return UpstreamListing(models)
