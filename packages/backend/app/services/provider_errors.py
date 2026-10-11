"""What to tell a user when their own key's provider fails.

On our keys a failure is ours to absorb: the fallback ladder retries, and
anything left is a generic "try again". On a user's own key it's theirs to
fix: a key that was revoked, a balance that ran out, a model that needs
another protocol. Each gets one sentence that says what happened and what to
do about it.
"""

from __future__ import annotations

from app.services.exceptions import (
    LLMProviderError,
    LLMRateLimitError,
    ModelUnavailableError,
    ModelUnsupportedError,
)

_OWN_KEY_PROVIDERS = {
    "openrouter": "OpenRouter",
    "opencode-go": "OpenCode Go",
    "opencode-zen": "OpenCode Zen",
}


def own_key_error_message(exc: BaseException) -> str | None:
    """A sentence for a failure on the user's own key; None on our keys."""
    name = _OWN_KEY_PROVIDERS.get(getattr(exc, "provider", None) or "")
    if name is None:
        return None
    if isinstance(exc, ModelUnsupportedError):
        return (
            f"{exc.model} can't be used here yet: {name} serves it over a protocol "
            "Paperstack doesn't support. Pick another model in Settings."
        )
    if isinstance(exc, ModelUnavailableError):
        return f"{name} doesn't serve {exc.model} any more. Pick another model in Settings."
    if isinstance(exc, LLMRateLimitError):
        return f"{name} is rate limiting your key. Try again in a moment."
    if isinstance(exc, LLMProviderError):
        if exc.status_code == 401:
            return f"{name} didn't accept your key. Check it in Settings."
        if exc.status_code == 402:
            return (
                f"Your {name} balance has run out. Add credit, or pick a "
                "Paperstack model in Settings."
            )
        if exc.status_code == 403:
            return (
                f"Your {name} key can't use this model. Check your plan, or pick "
                "another model in Settings."
            )
    return f"{name} couldn't answer. Try again, or pick another model in Settings."
