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


# OpenCode serves some models over the Messages API too (claude-haiku-5-5 and
# minimax-m2.7 on Go, every Claude model on Zen). Those calls use the same SDK,
# pointed at OpenCode with the key in hand: ours or a user's. One base client
# owns the connection pool; each call gets a copy with its key and base URL,
# which shares that pool.
_opencode_base: anthropic.AsyncAnthropic | None = None


def get_opencode_messages_client(
    base_url: str, api_key: str
) -> anthropic.AsyncAnthropic:
    """A Messages client for OpenCode at ``base_url``, authenticated as ``api_key``.

    ``base_url`` is the host and plan prefix without ``/v1`` (the SDK appends
    ``/v1/messages``). The key goes as ``x-api-key``: OpenCode's Messages
    endpoint refuses a Bearer-only request. No SDK retries: a failure goes
    straight to LLMService, whose fallback ladder decides what happens next.
    """
    global _opencode_base
    if _opencode_base is None:
        _opencode_base = anthropic.AsyncAnthropic(
            api_key="unset",
            base_url=base_url,
            max_retries=0,
            timeout=anthropic.Timeout(
                settings.HTTP_TIMEOUT_READ,
                connect=settings.HTTP_TIMEOUT_CONNECT,
            ),
        )
    return _opencode_base.with_options(api_key=api_key, base_url=base_url)


async def close_anthropic_client() -> None:
    """Close the shared clients at shutdown; a no-op for any never built."""
    global _client, _opencode_base
    for client, what in ((_client, "Claude"), (_opencode_base, "OpenCode Messages")):
        if client is None:
            continue
        try:
            await client.close()
        except Exception:
            logger.warning("Closing the %s client failed", what, exc_info=True)
    _client = None
    _opencode_base = None
