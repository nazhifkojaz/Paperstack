"""Find which wire format an OpenCode model answers in, for free.

Asked in a format it has no translation for, an OpenCode model answers
``ModelProtocolUnsupported`` before anything else is read. Asked in one it
has, the same empty request fails validation instead, and with a zero output
limit nothing ever runs (probed on all 45 Go models, 2026-10-12; without the
zero limit Grok ran an empty Responses request). So one empty request per
format tells the formats apart at no cost, on whichever key is in hand.

Detection runs when a call is refused: the dispatcher rules out the format it
tried, probes the rest here, and retries once in the one found. The result is
remembered in ``model_formats``, so each model is probed once, not per call.
"""

from __future__ import annotations

import asyncio
import json
import logging

import httpx

from app.services.model_formats import (
    FORMATS,
    NONE,
    model_formats,
    source_for_provider,
)

logger = logging.getLogger(__name__)

# Path and body per format. The zero output limit is what keeps a probe from
# running on a format the model has: validation fails before generation.
_PROBES: dict[str, tuple[str, dict]] = {
    "chat": ("chat/completions", {"messages": [], "max_tokens": 0}),
    "messages": ("messages", {"messages": [], "max_tokens": 0}),
    "responses": ("responses", {"input": [], "max_output_tokens": 0}),
}

_locks: dict[tuple[str, str], asyncio.Lock] = {}


def _lock(source: str, model: str) -> asyncio.Lock:
    return _locks.setdefault((source, model), asyncio.Lock())


def is_protocol_refusal(body: str) -> bool:
    """Whether a response body is OpenCode's ``ModelProtocolUnsupported``."""
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        return False
    err = data.get("error") if isinstance(data, dict) else None
    return isinstance(err, dict) and err.get("type") == "ModelProtocolUnsupported"


async def detect_format(
    http: httpx.AsyncClient,
    *,
    provider: str,
    model: str,
    base_url: str,
    headers: dict[str, str],
    ruled_out: frozenset[str] = frozenset(),
) -> str | None:
    """The format ``model`` answers in on ``provider``, learned and remembered.

    ``ruled_out`` holds formats just refused. Returns ``'none'`` when every
    format refuses, or None when the probe couldn't tell — a key or plan
    problem (401/403) or the provider unreachable — in which case nothing is
    remembered and the caller raises its original error.

    ``headers`` must authenticate every endpoint: Messages wants the key as
    ``x-api-key`` (a Bearer-only request gets 401 there).
    """
    source = source_for_provider(provider)
    if source is None:
        return None
    async with _lock(source, model):
        # Another request may have learned it while this one waited.
        known = model_formats.format_for(source, model)
        if known not in ruled_out:
            return known
        for fmt in FORMATS:
            if fmt in ruled_out:
                continue
            path, body = _PROBES[fmt]
            try:
                resp = await http.post(
                    f"{base_url}/{path}",
                    headers=headers,
                    json={"model": model, **body},
                )
            except httpx.HTTPError as exc:
                logger.warning("Probing %s for %s failed: %s", fmt, model, exc)
                return None
            if resp.status_code in (401, 403):
                return None
            if not is_protocol_refusal(resp.text):
                logger.info("%s answers in %s on %s", model, fmt, source)
                model_formats.record(provider, model, fmt)
                return fmt
        logger.warning("%s answers in no format the app speaks on %s", model, source)
        model_formats.record(provider, model, NONE)
        return NONE
