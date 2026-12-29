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

    # LLM Providers (in-house keys). OpenCode Go serves free-tier chat
    # completions; OpenRouter remains for BYOK, embeddings, rerank, and the
    # free-tier fallback default for BYOK users without a model preference.
    OPENROUTER_API_KEY: str | None = None
    OPENCODE_API_KEY: str | None = None
    # OpenCode model retried once when the primary Go model is rate-limited,
    # times out, or 5xxes. It bills against the same Go plan, so it covers a
    # model outage but not the plan's dollar cap running out. (The old target,
    # the free ox-alpha-free, left OpenCode's list and now 400s.) None
    # disables the fallback.
    OPENCODE_FALLBACK_MODEL: str | None = "deepseek-v4.1-flash"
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

    # Embedding — server key reused from OPENROUTER_API_KEY

    # Daily credit budget for users on the in-house key, in whole credits.
    # One credit buys 1,000 weighted tokens, where the weight is the model's
    # credit_multiplier — so the same budget stretches three times further on
    # PaperFast than on PaperSmart. -1 means unlimited.
    #
    # These are the code-level fallback: the tier_quotas table wins whenever it
    # has a `daily_credits` row, and /admin -> Tiers edits that table. Users on
    # their own OpenRouter key are never charged and never gated, on any tier.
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

    # OpenRouter reasoning (thinking) mode
    OPENROUTER_REASONING_ENABLED: bool = True
    OPENROUTER_REASONING_EFFORT: str = "medium"  # "low" | "medium" | "high"
    OPENROUTER_REASONING_TIMEOUT_READ: float = (
        180.0  # Longer timeout for reasoning calls
    )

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

    # Cross-encoder reranker (second retrieval stage). Retrieval pulls a
    # RERANKER_POOL_K candidate pool via hybrid search and re-orders it before
    # truncating to top_k. Set RERANKER_MODEL to None to disable entirely
    # (behaviour identical to the pre-reranker path).
    #
    # RERANKER_BACKEND selects the implementation: "openrouter" calls OpenRouter
    # /v1/rerank (no extra deps); "local" loads a HuggingFace cross-encoder via
    # torch + sentence-transformers (lazy, e.g. "BAAI/bge-reranker-v2-m3").
    #
    # Default is voyageai/rerank-2.5-lite: billed per *token* ($0.02/M) rather
    # than per search, ~$0.45/1k chat messages at POOL_K=50 and ~400-token
    # chunks. Note the per-token model means cost scales with RERANKER_POOL_K,
    # unlike Cohere's flat per-search pricing. Voyage bills
    # (query_tokens x n_docs) + sum(doc_tokens).
    #
    # RERANKER_FALLBACK_MODEL is consulted only on a 402 (out of credits) from
    # the primary model — the :free slug keeps rerank alive when credits run
    # out. Nemotron is a vision-RAG reranker used here on text only, so treat it
    # as degraded-mode quality, not a peer of the primary.
    RERANKER_MODEL: str | None = "voyageai/rerank-2.5-lite"
    RERANKER_BACKEND: str = "openrouter"
    RERANKER_FALLBACK_MODEL: str | None = "nvidia/llama-nemotron-rerank-vl-1b-v2:free"
    RERANKER_POOL_K: int = 50

    # In collection chat, cap how many pool candidates a single PDF may
    # contribute before reranking, so one long paper can't crowd out the rest.
    COLLECTION_RERANK_PER_PDF_CAP: int = 6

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
