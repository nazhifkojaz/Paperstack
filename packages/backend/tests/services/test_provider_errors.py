"""Tests for the sentence a user gets when their own key's provider fails."""

import pytest

from app.services.exceptions import (
    LLMProviderError,
    LLMRateLimitError,
    ModelUnavailableError,
    ModelUnsupportedError,
)
from app.services.provider_errors import own_key_error_message


@pytest.mark.parametrize(
    "exc, expected",
    [
        (LLMProviderError("opencode-go", 401), "OpenCode Go didn't accept your key"),
        (LLMProviderError("opencode-go", 402), "Your OpenCode Go balance has run out"),
        (LLMProviderError("opencode-zen", 403), "Your OpenCode Zen key can't use"),
        (LLMRateLimitError("opencode-go"), "OpenCode Go is rate limiting your key"),
        (
            ModelUnsupportedError("opencode-go", "gpt-6-luna"),
            "gpt-6-luna can't be used here yet",
        ),
        (
            ModelUnavailableError("opencode-zen", "old-model"),
            "OpenCode Zen doesn't serve old-model any more",
        ),
        (LLMProviderError("opencode-go", 500), "OpenCode Go couldn't answer"),
    ],
)
def test_an_own_key_failure_says_what_to_do(exc, expected):
    assert expected in own_key_error_message(exc)


@pytest.mark.parametrize("provider", ["opencode", "anthropic"])
def test_our_keys_get_nothing_here(provider):
    # Failures on our keys are retried on the fallback; what's left is generic.
    assert own_key_error_message(LLMProviderError(provider, 401)) is None


def test_non_provider_errors_get_nothing_here():
    assert own_key_error_message(ValueError("boom")) is None
