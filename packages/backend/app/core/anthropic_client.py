"""Process-wide Claude client.

Separate from ``http_client.HTTPClientState`` on purpose: the ``anthropic`` SDK
1.x runs on ``httpx2``, not ``httpx``, so it cannot share the pooled
``httpx.AsyncClient`` the other providers use — an object from one package is
rejected by the other at request time. The SDK pools its own connections.

Created lazily rather than at startup so that a deployment without
``ANTHROPIC_API_KEY`` never builds one: every Claude-served catalog row then
falls straight through to its OpenCode fallback.
"""

from __future__ import annotations

import logging

import anthropic

from app.core.config import settings

logger = logging.getLogger(__name__)

_client: anthropic.AsyncAnthropic | None = None


def get_anthropic_client() -> anthropic.AsyncAnthropic | None:
    """The shared client, or None when no key is configured."""
    global _client
    if _client is None and settings.ANTHROPIC_API_KEY:
        _client = anthropic.AsyncAnthropic(
            api_key=settings.ANTHROPIC_API_KEY,
            # One quick retry, then LLMService's own fallback takes over. The
            # SDK default (two retries with backoff) would hold the user's
            # request on a 429/529 while the OpenCode fallback sits idle.
            max_retries=1,
            timeout=anthropic.Timeout(
                settings.HTTP_TIMEOUT_READ,
                connect=settings.HTTP_TIMEOUT_CONNECT,
            ),
        )
    return _client


async def close_anthropic_client() -> None:
    """Close the shared client at shutdown; a no-op if none was built."""
    global _client
    if _client is not None:
        try:
            await _client.close()
        except Exception:
            logger.warning("Closing the Claude client failed", exc_info=True)
        _client = None
