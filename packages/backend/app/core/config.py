from typing import Self

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _emails(value: str) -> frozenset[str]:
    return frozenset(e.strip().lower() for e in value.split(",") if e.strip())


class Settings(BaseSettings):
    PROJECT_NAME: str = "Paperstack"
    VERSION: str = "0.1.0"
    API_V1_STR: str = "/v1"

    # Database
    DATABASE_URL: str
    DEV_DATABASE_URL: str | None = None

    @property
    def effective_database_url(self) -> str:
        return self.DEV_DATABASE_URL or self.DATABASE_URL

    # Security
    JWT_SECRET: str
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_EXPIRE_MINUTES: int = 30
    JWT_REFRESH_EXPIRE_DAYS: int = 30
    ENCRYPTION_KEY: str

    # GitHub OAuth
    GITHUB_CLIENT_ID: str
    GITHUB_CLIENT_SECRET: str

    # The new app: its address, and a GitHub OAuth app that only signs people in
    # and never sees their repos. While the address is empty, its sign-in is off.
    APP_URL: str = ""  # https://beta.example.com, without a slash at the end
    GITHUB_LOGIN_CLIENT_ID: str = ""
    GITHUB_LOGIN_CLIENT_SECRET: str = ""
    # Who may sign in there: email addresses with commas between them, or * for
    # everyone. ADMIN_EMAILS always may.
    APP_ALLOWED_EMAILS: str = ""

    # What the new app's privacy page and terms say about who runs this copy of
    # Paperstack: a name, an email address for questions and complaints, and a
    # sentence about where the server and the files are.
    OPERATOR_NAME: str = ""
    CONTACT_EMAIL: str = ""
    HOSTING: str = ""
    # The AGPL gives everyone who uses the app a right to its source code. Whoever
    # runs a changed copy has to link to their own.
    SOURCE_URL: str = "https://github.com/nazhifkojaz/Paperstack"

    @model_validator(mode="after")
    def _public_needs_pages(self) -> Self:
        """Nobody may sign up before the privacy page is complete, and true."""
        is_public = self.APP_URL.startswith("https://") and (
            "*" in _emails(self.APP_ALLOWED_EMAILS)
        )
        if not is_public:
            return self
        if not (self.OPERATOR_NAME and self.CONTACT_EMAIL and self.HOSTING):
            raise ValueError(
                "APP_ALLOWED_EMAILS=* needs OPERATOR_NAME, CONTACT_EMAIL and HOSTING, "
                "because the privacy page shows them."
            )
        if self.TRAINING_DATA_LOGGING_ENABLED:
            raise ValueError(
                "APP_ALLOWED_EMAILS=* doesn't go with TRAINING_DATA_LOGGING_ENABLED: "
                "the privacy page says that nothing is collected for training."
            )
        return self

    @model_validator(mode="after")
    def _app_needs_github(self) -> Self:
        self.APP_URL = self.APP_URL.rstrip("/")
        github = self.GITHUB_LOGIN_CLIENT_ID and self.GITHUB_LOGIN_CLIENT_SECRET
        if self.APP_URL and not github:
            raise ValueError("APP_URL needs the two GITHUB_LOGIN_* settings.")
        return self

    # Google OAuth + Drive
    GOOGLE_CLIENT_ID: str
    GOOGLE_CLIENT_SECRET: str
    BACKEND_URL: str = "http://localhost:8000"  # Used to construct OAuth redirect URIs

    # CORS
    FRONTEND_URL: str = "http://localhost:5173"

    # Admin bootstrap. Comma-separated emails; a user whose *verified* provider
    # email matches is promoted to role='admin' on every login. Promotion is
    # one-way — removing an email here never demotes an existing admin, so an
    # env edit can't lock you out mid-incident. Demote via the admin console.
    ADMIN_EMAILS: str = ""

    # Where papers are stored: a private bucket on Cloudflare R2 or another
    # S3-compatible service. Fill in all four, or none to keep storing papers in
    # each user's GitHub repo or Google Drive.
    FILES_ENDPOINT_URL: str = ""  # https://<account id>.r2.cloudflarestorage.com
    FILES_BUCKET: str = ""
    FILES_ACCESS_KEY_ID: str = ""
    FILES_SECRET_ACCESS_KEY: str = ""

    @property
    def files_hosted(self) -> bool:
        return bool(self.FILES_BUCKET)

    @model_validator(mode="after")
    def _files_all_or_none(self) -> Self:
        values = (
            self.FILES_ENDPOINT_URL,
            self.FILES_BUCKET,
            self.FILES_ACCESS_KEY_ID,
            self.FILES_SECRET_ACCESS_KEY,
        )
        if any(values) and not all(values):
            raise ValueError("Fill in all four FILES_* settings, or none of them.")
        return self

    # Also the limit in the host's Nginx (client_max_body_size).
    MAX_PDF_BYTES: int = 50 * 1024 * 1024

    # Rate Limiting
    RATE_LIMIT_AUTH_OAUTH: str = "10/minute"
    RATE_LIMIT_AUTH_REFRESH: str = "20/minute"
    RATE_LIMIT_AUTH_ME: str = "60/minute"
    RATE_LIMIT_AUTH_LOGOUT: str = "30/minute"
    # Signup. Keyed per user rather than per IP (see user_or_ip in
    # app/middleware/rate_limit.py): these are authenticated routes, and every
    # account must call /setup exactly once, so an IP budget would throttle a
    # lab, a department, or a mobile carrier's NAT — precisely the burst a
    # launch produces. The username check is called on a 400ms debounce while
    # the user types, so it needs more headroom than the writes beside it.
    RATE_LIMIT_PROFILE_USERNAME: str = "30/minute"
    RATE_LIMIT_PROFILE_SETUP: str = "10/minute"
    RATE_LIMIT_PROFILE_UPDATE: str = "20/minute"

    # Our key for OpenCode Go, which serves the Paperstack models and the
    # embeddings that search runs on.
    OPENCODE_API_KEY: str | None = None
    # OpenCode model retried once when the primary Go model is rate-limited,
    # times out, or 5xxes. It bills against the same Go plan, so it covers a
    # model outage but not the plan's dollar cap running out. It has to be
    # another model than the Paper* ones use, or they have nothing to fall back
    # on. None disables the fallback.
    OPENCODE_FALLBACK_MODEL: str | None = "glm-5.3-flash"
    # Claude, funded by the Max plan's monthly API credits. Serves any app-key
    # catalog row whose provider is 'anthropic'; unset, those rows fall back to
    # their OpenCode model. The spend ceiling is the Console workspace limit,
    # not anything in this app.
    ANTHROPIC_API_KEY: str | None = None
    # Thinking depth for Claude: one-shot calls (chat replies, summaries,
    # highlights) and agent tool rounds. Effort is the cost/latency lever on
    # the 5.x models, which reject the sampling params the other paths send.
    ANTHROPIC_EFFORT: str = "low"
    ANTHROPIC_AGENT_EFFORT: str = "medium"

    # Auto-highlight rate limits
    RATE_LIMIT_AUTO_HIGHLIGHT_QUOTA: str = "30/minute"
    RATE_LIMIT_AUTO_HIGHLIGHT_CACHE: str = "30/minute"
    RATE_LIMIT_AUTO_HIGHLIGHT_ANALYZE: str = "20/minute"

    # Every route that spends the credit budget on a provider call. The daily
    # counters used to bound a retry loop by burning a unit *before* the call;
    # under gate-then-settle a failed call costs nothing, which is right on its
    # own but leaves a client hammering a 429-ing provider with nothing to stop
    # it. Keyed by IP (see middleware/rate_limit.get_identifier), not user.
    RATE_LIMIT_AI_GENERATION: str = "20/minute"

    # Auto-highlight thorough-mode batch concurrency. 1 preserves the historic
    # sequential behavior. Raising it overlaps LLM network calls across batches
    # (bounded by _MAX_THOROUGH_CONCURRENCY in auto_highlight_service).
    AUTO_HIGHLIGHT_THOROUGH_CONCURRENCY: int = 1
    RATE_LIMIT_API_KEYS: str = "10/minute"
    # Admin console. Higher than the user-facing limits because the console
    # fans out several reads per page load, but still bounded.
    RATE_LIMIT_ADMIN: str = "120/minute"
    RATE_LIMIT_PDF_CHECK_URL: str = "10/minute"
    RATE_LIMIT_REINDEX: str = "5/minute"
    RATE_LIMIT_EXPORT: str = "5/hour"

    # Daily credit budget for users on the in-house key, in whole credits.
    # One credit buys 1,000 weighted tokens, where the weight is the model's
    # credit_multiplier — so the same budget stretches three times further on
    # PaperFast than on PaperSmart. -1 means unlimited.
    #
    # These are the code-level fallback: the tier_quotas table wins whenever it
    # has a `daily_credits` row, and /admin -> Tiers edits that table. Users on
    # their own key are never charged and never gated, on any tier.
    QUOTA_CREDITS_DAILY: int = 200
    QUOTA_PAID_CREDITS_DAILY: int = 2000

    # Room for papers in our own storage, in MB of a million bytes. -1 means no
    # limit. Like the credits, a `storage_mb` row in tier_quotas wins over these.
    STORAGE_LIMIT_MB: int = 1000
    STORAGE_PAID_LIMIT_MB: int = 10_000

    # What one LLM call costs when the provider reports no usage block at all.
    # Charging zero would make an unreported model free to spin on; charging a
    # large guess would punish users for a provider's omission. A flat ~1K
    # tokens is the order of magnitude of the smallest real call here.
    DEFAULT_UNREPORTED_CALL_TOKENS: int = 1000

    # Near-duplicate detection threshold (cosine similarity) for collections.
    DUPLICATE_SIMILARITY_THRESHOLD: float = 0.95
    # Cap on near-duplicate pairs returned per collection (bounds the pgvector
    # self-join result set on large collections).
    DUPLICATE_MAX_PAIRS: int = 20

    # Collection knowledge graph (Phase 5, C1). Nodes are papers, edges are
    # semantic similarity + citation/shared-reference links, built server-side
    # and rendered client-side. Tunable without code changes.
    GRAPH_MAX_NODES: int = 150
    GRAPH_SEMANTIC_EDGE_FLOOR: float = 0.40
    GRAPH_SEMANTIC_TOP_K: int = 5
    GRAPH_SHARED_REF_JACCARD: float = 0.15
    # Per-node top-k cap on shared-reference edges (mirrors the semantic top-k;
    # `cites` edges stay uncapped — they are factual and sparse).
    GRAPH_SHARED_TOP_K: int = 5

    # Chat rate limits
    RATE_LIMIT_CHAT_CONVERSATIONS: str = "30/minute"
    RATE_LIMIT_SEMANTIC_SEARCH: str = "10/minute"
    RATE_LIMIT_PASSAGES: str = "60/minute"  # while someone types

    # Chunking (Phase C, Phase 3): the chunker sizes by TOKENS, not characters,
    # using tiktoken's cl100k_base encoding (matches the embedding model family
    # and uses the 8K context window properly). CHUNK_SIZE/CHUNK_OVERLAP are
    # retained for backwards compatibility but are no longer read by the chunker.
    CHUNK_SIZE: int = 800
    CHUNK_OVERLAP: int = 150
    CHUNK_SIZE_TOKENS: int = 400
    CHUNK_OVERLAP_TOKENS: int = 64

    # Extraction backend: which DocumentExtractor implementation produces the
    # ExtractedDocument that the chunker walks. "pymupdf" is the legacy
    # font-heuristic extractor; "pymupdf4llm" is the new Markdown-based one
    # (Phase C). Default flipped to "pymupdf4llm" in Phase 6 after the golden
    # corpus passed; the legacy backend remains available via config override.
    EXTRACTION_BACKEND: str = "pymupdf4llm"  # "pymupdf" | "pymupdf4llm"

    # Contextual retrieval: prepend "Paper: <title>\nSection: <section>" to
    # each chunk's text before embedding. The raw `content` column is
    # unaffected; only the embedding vector uses the contextualized text.
    # Legacy chunks (pre-this-flag) and any chunk indexed while this is False
    # embed the raw content directly.
    CONTEXTUAL_RETRIEVAL_ENABLED: bool = True

    # Retrieval top_k values
    CHAT_TOP_K_SINGLE_PDF: int = 10
    CHAT_TOP_K_COLLECTION: int = 8
    EXPLAIN_TOP_K: int = 4

    # Hybrid search weights
    HYBRID_SEMANTIC_WEIGHT: float = 0.7
    HYBRID_KEYWORD_WEIGHT: float = 0.3

    # --- OpenAlex (related-work recommender) ---
    # mailto for OpenAlex's polite pool (faster, more reliable rate limits).
    OPENALEX_MAILTO: str = "paperstack@example.com"  # override in env
    RECOMMENDATIONS_MAX_RESULTS: int = 10
    # A work must be cited by at least this many member papers to be suggested.
    RECOMMENDATIONS_MIN_CITING: int = 2
    # Cap OpenAlex backfill lookups per recommendations request (first call on a
    # large collection stays bounded; the rest fill in on subsequent requests).
    RECOMMENDATIONS_MAX_BACKFILL: int = 25

    # Training data logging
    TRAINING_DATA_LOGGING_ENABLED: bool = False
    TRAINING_DATA_DEFAULT_ELIGIBLE: bool = False
    TRAINING_DATA_CONSENT_VERSION: str | None = None

    # --- Agent chat harness (docs/plans/2026-08-24-agentic-chat-harness.md) ---
    # Cold-start fallbacks; the live values sit in app_settings and are edited
    # from /admin. AGENT_CHAT_ENABLED is the rollout kill switch: false keeps
    # every chat on the one-shot RAG path.
    AGENT_CHAT_ENABLED: bool = False
    AGENT_MAX_STEPS: int = 5
    AGENT_MAX_TOOL_OUTPUT_CHARS: int = 4000
    # Ships with the harness but has no effect until the text-protocol rung
    # (plan Task 7) lands; models without supports_tools go straight to
    # one-shot RAG until then.
    AGENT_TEXT_PROTOCOL_ENABLED: bool = True
    AGENT_REQUIRE_GROUNDING: bool = True
    # Embedding-similarity off-topic pre-gate. Default off: the threshold must
    # be tuned from telemetry first, and the loop must never false-positive on
    # paper-adjacent externals.
    AGENT_INTENT_GATE_ENABLED: bool = False
    AGENT_INTENT_GATE_MIN_SIMILARITY: float = 0.15

    # HTTP Client Connection Pooling
    HTTP_CONNECTION_LIMIT: int = 100  # Max concurrent connections
    HTTP_TIMEOUT_CONNECT: float = 10.0  # Connection timeout in seconds
    HTTP_TIMEOUT_READ: float = 120.0  # Read timeout in seconds (for LLM streaming)
    HTTP_MAX_KEEPALIVE: int = 20  # Max idle connections to keep alive

    @property
    def admin_email_set(self) -> frozenset[str]:
        """Normalised ADMIN_EMAILS as a lowercase set for case-insensitive matching."""
        return _emails(self.ADMIN_EMAILS)

    def may_use_app(self, verified_email: str | None) -> bool:
        """Whether someone may sign in to the new app."""
        allowed = _emails(self.APP_ALLOWED_EMAILS)
        return "*" in allowed or (
            verified_email is not None
            and verified_email.lower() in allowed | self.admin_email_set
        )

    model_config = SettingsConfigDict(
        env_file=".env", case_sensitive=True, extra="ignore"
    )


settings = Settings()
