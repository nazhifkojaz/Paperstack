"""Custom exceptions for service layer."""


class LLMRateLimitError(Exception):
    def __init__(self, provider: str):
        self.provider = provider
        super().__init__(
            f"{provider.upper()} API rate limit exceeded. Please wait a moment and try again."
        )


class LLMProviderError(Exception):
    def __init__(self, provider: str, status_code: int, detail: str = ""):
        self.provider = provider
        self.status_code = status_code
        super().__init__(
            f"{provider.upper()} API error ({status_code}): {detail}"
            if detail
            else f"{provider.upper()} API error ({status_code})"
        )


class LLMRefusalError(LLMProviderError):
    """The model declined the request (``stop_reason: "refusal"``).

    An HTTP 200 carrying no answer, so it is recorded with status 200. Claude's
    safety classifiers decline in categories such as ``frontier_llm`` — which a
    paper about training language models can trip — so a refusal is something
    to fall back from, not a bug.
    """

    def __init__(self, provider: str, category: str | None = None):
        self.category = category
        super().__init__(provider, 200, f"refused ({category or 'uncategorised'})")


class AnthropicUnavailableError(LLMProviderError):
    """A catalog row routes to Claude but no ANTHROPIC_API_KEY is configured."""

    def __init__(self) -> None:
        super().__init__("anthropic", 0, "ANTHROPIC_API_KEY is not configured")


class ModelUnsupportedError(LLMProviderError):
    """The provider lists the model but won't serve it in the format asked.

    OpenCode answers ``ModelProtocolUnsupported`` when a model is asked in a
    wire format it has no translation for (Chat Completions, Anthropic
    Messages, OpenAI Responses). The dispatcher detects the format it does
    speak and retries; this reaches a caller only when it speaks none of them,
    where another model is the fix.
    """

    def __init__(self, provider: str, model: str, detail: str = ""):
        self.model = model
        super().__init__(provider, 400, detail or f"{model} needs another protocol")


class ModelUnavailableError(LLMProviderError):
    """The provider doesn't serve this model at all any more.

    OpenCode answers ``Model is unavailable`` for an id it has retired or
    never had, the way ``ox-alpha-free`` went. Unlike a malformed request, a
    different model would answer, so the app-key ladder falls back on it.
    """

    def __init__(self, provider: str, model: str, detail: str = ""):
        self.model = model
        super().__init__(provider, 400, detail or f"{model} is unavailable")


class ModelUnavailableForUser(Exception):
    """A pick on the user's own key names a model known not to work here."""

    def __init__(self, source: str, model: str):
        self.source = source
        self.model = model
        super().__init__(
            f"{model} can't be used here yet. Pick another model in Settings."
        )


class EmbeddingError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class RerankError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class IndexingError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


# API Key Service Exceptions


class ApiKeyNotFoundError(Exception):
    def __init__(self, quota_type: str = "general"):
        self.quota_type = quota_type
        super().__init__(
            f"No API key configured and {quota_type} quota exhausted. "
            "Please add an API key in Settings."
        )


_SOURCE_NAMES = {
    "openrouter": "OpenRouter",
    "opencode-go": "OpenCode Go",
    "opencode-zen": "OpenCode Zen",
}


class KeyNotConnectedError(ApiKeyNotFoundError):
    """A pick on the user's own key, with no such key connected any more."""

    def __init__(self, source: str):
        self.quota_type = source
        self.source = source
        name = "OpenRouter" if source == "openrouter" else "OpenCode"
        Exception.__init__(
            self,
            f"This uses your {_SOURCE_NAMES.get(source, source)} model, but no "
            f"{name} key is connected. Connect it in Settings, or pick a "
            "Paperstack model.",
        )


class QuotaExhaustedError(Exception):
    def __init__(self, quota_type: str, remaining: int = 0):
        self.quota_type = quota_type
        self.remaining = remaining
        super().__init__(
            f"{quota_type.replace('_', ' ').title()} quota exhausted ({remaining} remaining). "
            "Please add an API key."
        )


# PDF Download Service Exceptions


class PdfDownloadError(Exception):
    pass


class GithubApiError(PdfDownloadError):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"GitHub API error ({status_code}): {detail}")


class ExternalUrlError(PdfDownloadError):
    def __init__(self, url: str, status_code: int | None = None, detail: str = ""):
        self.url = url
        self.status_code = status_code
        detail_msg = f": {detail}" if detail else ""
        status_msg = f" (HTTP {status_code})" if status_code else ""
        super().__init__(f"Failed to download from {url}{status_msg}{detail_msg}")


class InvalidPdfSourceError(PdfDownloadError):
    pass


# Indexing Service Exceptions


class TextExtractionError(IndexingError):
    pass


class ChunkingError(IndexingError):
    pass


class IndexInProgressError(IndexingError):
    def __init__(self, pdf_id: str, updated_at):
        self.pdf_id = pdf_id
        self.updated_at = updated_at
        super().__init__(
            f"PDF {pdf_id} indexing is in progress (started {updated_at}). "
            "Please try again shortly."
        )
