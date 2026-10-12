"""A provider's own record of an assistant turn, carried through the agent loop.

Everything above ``LLMService`` keeps history in the OpenAI shape. Some
providers need more than that shape holds to continue a tool loop well: Claude
replays its thinking blocks unchanged, a Responses model its (encrypted)
reasoning items. So a tool round's assistant message carries the provider's
native items beside its OpenAI-shaped fields, under a private key that
``strip_private_keys`` removes before any payload is built.

Native items only make sense to the endpoint and model that produced them:
Claude's signed thinking sent to another model over Messages is a 400 at best.
So they are tagged with who produced them, and replayed verbatim only to that
same format, provider and model; anyone else gets the turn rebuilt from its
OpenAI-shaped fields, which are always present. The tag names the model the
request asked for, which is what the next round asks for too (a Claude
server-side rescue answers as another model inside the same call).

Kept free of ``llm_service`` imports so that module can import this one.
"""

from __future__ import annotations

from typing import Any

NATIVE_KEY = "_native"


def attach(
    message: dict[str, Any],
    *,
    fmt: str,
    provider: str,
    model: str,
    items: list[dict],
) -> dict[str, Any]:
    """Tag ``message`` with the native items its producer will want back."""
    message[NATIVE_KEY] = {
        "format": fmt,
        "provider": provider,
        "model": model,
        "items": items,
    }
    return message


def native_for(
    message: dict, *, fmt: str, provider: str, model: str
) -> list[dict] | None:
    """The native items to replay verbatim, or None to rebuild the turn."""
    native = message.get(NATIVE_KEY)
    if not isinstance(native, dict):
        return None
    if (native.get("format"), native.get("provider"), native.get("model")) != (
        fmt,
        provider,
        model,
    ):
        return None
    items = native.get("items")
    return list(items) if isinstance(items, list) else None
