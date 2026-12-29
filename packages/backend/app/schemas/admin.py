"""Request/response schemas for the admin console."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.usage_service import UsageFeature


# --- models ---------------------------------------------------------------


class AdminModelResponse(BaseModel):
    id: uuid.UUID
    model_id: str
    # Provider-side id actually sent; None means model_id is used as-is.
    upstream_model: Optional[str] = None
    # OpenCode model retried when this one's provider fails; None means the
    # global OPENCODE_FALLBACK_MODEL.
    fallback_model: Optional[str] = None
    provider: str
    label: str
    description: str
    enabled: bool
    min_tier: str
    sort_order: int
    is_provider_default: bool
    supports_tools: bool
    # Weight on (input + output) tokens when charging the credit budget.
    credit_multiplier: float = 1.0
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())


class AdminModelListResponse(BaseModel):
    models: list[AdminModelResponse]


class UpstreamModelEntry(BaseModel):
    id: str
    name: Optional[str] = None
    deprecated: bool = False
    # OpenCode: the wire format it was found answering in, when not chat
    # ('messages' or 'responses'); 'none' when it answers in none of them.
    # Null for chat and for providers that only speak one. See model_formats.
    format: Optional[Literal["messages", "responses", "none"]] = None
    # Refused in every format the app speaks (format == 'none').
    unsupported: bool = False


class UpstreamModelListResponse(BaseModel):
    provider: Literal["opencode", "opencode-zen", "anthropic"]
    models: list[UpstreamModelEntry]
    # Why the list is empty, when it is. The console still accepts a typed id.
    error: Optional[str] = None
    # OpenCode only: the model every row without its own fallback_model
    # retries on (settings.OPENCODE_FALLBACK_MODEL).
    global_fallback: Optional[str] = None


# The credit_multiplier column is Numeric(6, 2) with a `> 0` check, so the
# usable range is 0.01 to 9999.99. A bare `gt=0` lets 0.001 through, where
# Postgres rounds it to 0.00 and trips the check, and lets 10000 through into
# a numeric overflow — neither of which the routes can report usefully.
_MULTIPLIER_BOUNDS = {"ge": 0.01, "le": 9999.99}


class AdminModelCreate(BaseModel):
    model_id: str = Field(min_length=1, max_length=128)
    upstream_model: Optional[str] = Field(default=None, min_length=1, max_length=128)
    fallback_model: Optional[str] = Field(default=None, min_length=1, max_length=128)
    # The catalog is the models on our keys. A user's own key reaches its
    # provider's models directly, so there is nothing to catalogue for it.
    provider: Literal["opencode", "anthropic"]
    label: str = Field(min_length=1, max_length=128)
    description: str = ""
    enabled: bool = True
    min_tier: Literal["free", "paid"] = "free"
    sort_order: int = 0
    is_provider_default: bool = False
    supports_tools: bool = False
    credit_multiplier: float = Field(default=1.0, **_MULTIPLIER_BOUNDS)
    model_config = ConfigDict(protected_namespaces=())


# Fields where an explicit null is a value rather than an omission.
_NULLABLE_UPDATE_FIELDS = frozenset({"upstream_model", "fallback_model"})


class AdminModelUpdate(BaseModel):
    # upstream_model and fallback_model are the fields where null is a value
    # rather than an omission: absent leaves them alone, an explicit null
    # clears the alias (model_id goes upstream as-is) or the fallback (the
    # global OPENCODE_FALLBACK_MODEL applies). Every other column here is
    # NOT NULL — see _reject_null_clears.
    upstream_model: Optional[str] = Field(default=None, min_length=1, max_length=128)
    fallback_model: Optional[str] = Field(default=None, min_length=1, max_length=128)
    # Moving a row between OpenCode and Claude is the same kind of edit as
    # re-pointing its upstream.
    provider: Optional[Literal["opencode", "anthropic"]] = None
    label: Optional[str] = Field(default=None, min_length=1, max_length=128)
    description: Optional[str] = None
    enabled: Optional[bool] = None
    min_tier: Optional[Literal["free", "paid"]] = None
    sort_order: Optional[int] = None
    is_provider_default: Optional[bool] = None
    supports_tools: Optional[bool] = None
    credit_multiplier: Optional[float] = Field(default=None, **_MULTIPLIER_BOUNDS)
    model_config = ConfigDict(protected_namespaces=())

    @model_validator(mode="before")
    @classmethod
    def _reject_null_clears(cls, data: Any) -> Any:
        """Only ``upstream_model`` and ``fallback_model`` can be cleared by null.

        Every other field maps to a NOT NULL column, so an explicit null gets
        as far as the commit before failing — after the audit entry is written
        and before ``config_service.refresh`` runs, which also costs the
        request any other edit it was carrying.
        """
        if not isinstance(data, dict):
            return data
        nulled = sorted(
            key
            for key, value in data.items()
            if value is None
            and key not in _NULLABLE_UPDATE_FIELDS
            and key in cls.model_fields
        )
        if nulled:
            raise ValueError(f"null is not a valid value for: {', '.join(nulled)}")
        return data


class AdminModelReorder(BaseModel):
    ordered_ids: list[uuid.UUID] = Field(min_length=1)


# --- tiers ----------------------------------------------------------------


class TierQuotaEntry(BaseModel):
    """One limit of a tier.

    ``feature`` is ``daily_credits`` (whole credits per day) or ``storage_mb``
    (room for papers, which has nothing to do with days). The route rejects
    anything else.
    """

    tier: Literal["free", "paid"]
    feature: str
    daily_limit: int = Field(ge=-1, description="-1 is unlimited")


class TierQuotaListResponse(BaseModel):
    quotas: list[TierQuotaEntry]


class TierQuotaUpdate(BaseModel):
    quotas: list[TierQuotaEntry] = Field(min_length=1)


# --- users ----------------------------------------------------------------


class AdminUserResponse(BaseModel):
    id: uuid.UUID
    email: Optional[str] = None
    display_name: Optional[str] = None
    role: str
    tier: str
    created_at: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class AdminUserListResponse(BaseModel):
    users: list[AdminUserResponse]
    total: int
    limit: int
    offset: int


class AdminUserUpdate(BaseModel):
    role: Optional[Literal["user", "admin"]] = None
    tier: Optional[Literal["free", "paid"]] = None


# --- settings -------------------------------------------------------------


class AdminSettingEntry(BaseModel):
    key: str
    label: str
    description: str
    type: str
    value: Any
    default: Any
    is_overridden: bool
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    choices: Optional[list[str]] = None


class AdminSettingsListResponse(BaseModel):
    settings: list[AdminSettingEntry]


class AdminSettingsUpdate(BaseModel):
    values: dict[str, Any] = Field(min_length=1)


# --- audit ----------------------------------------------------------------


class AdminAuditEntry(BaseModel):
    id: uuid.UUID
    actor_user_id: Optional[uuid.UUID] = None
    actor_email: Optional[str] = None
    action: str
    target_type: str
    target_id: Optional[str] = None
    before: Optional[Any] = None
    after: Optional[Any] = None
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class AdminAuditListResponse(BaseModel):
    entries: list[AdminAuditEntry]
    total: int
    limit: int
    offset: int


# --- usage dashboard ---------------------------------------------------------


class DashboardOverview(BaseModel):
    """Stat cards for /admin/dashboard.

    Token fields are nullable: null means "no events reported tokens today",
    which the UI must render as "—", never 0 (landmine 2).
    """

    total_users: int
    signups_7d: int
    signups_30d: int
    active_users_today: int
    events_today: int
    errors_today: int
    tokens_in_today: Optional[int] = None
    tokens_out_today: Optional[int] = None
    tokens_cached_today: Optional[int] = None


class DashboardUsageDay(BaseModel):
    """One UTC day bucket for a daily series (overview, feature, user).

    ``errors`` is the per-day count of status='error' rows, so an error
    overlay on the calls chart shares the exact calls scale. Token fields
    stay nullable: null means "not reported", never 0 (landmine 2).
    """

    date: datetime
    events: int
    errors: int
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None
    active_users: int


class DashboardFeatureUsage(BaseModel):
    feature: UsageFeature
    events: int
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None


class DashboardGrowthDay(BaseModel):
    """Daily signups — from users.created_at, independent of usage_events."""

    date: datetime
    signups: int


class DashboardActivityDay(BaseModel):
    """Daily PDF uploads and chat messages for the window."""

    date: datetime
    pdfs: int
    chat_messages: int


class DashboardUsageResponse(BaseModel):
    days: int
    series: list[DashboardUsageDay]
    features: list[DashboardFeatureUsage]
    growth: list[DashboardGrowthDay]
    activity: list[DashboardActivityDay]


class DashboardModelRow(BaseModel):
    """One (model, provider, key_mode) aggregate over the window."""

    model: str
    provider: str
    key_mode: str
    requests: int
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None
    avg_latency_ms: Optional[float] = None
    errors: int


class DashboardModelsResponse(BaseModel):
    days: int
    models: list[DashboardModelRow]


class DashboardTopUserRow(BaseModel):
    user_id: Optional[uuid.UUID] = None
    email: Optional[str] = None
    display_name: Optional[str] = None
    events: int
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None
    total_tokens: Optional[int] = None


class DashboardTopUsersResponse(BaseModel):
    days: int
    users: list[DashboardTopUserRow]


class DashboardFeatureDetailResponse(BaseModel):
    """Drill-down payload for one feature over the window.

    Token fields stay nullable: null means "no events reported tokens",
    which the UI renders as "—", never 0 (landmine 2). ``series`` is
    zero-filled over the same UTC day range as the overview; ``models``
    groups by (model, provider, key_mode) and ``users`` is capped at 10.
    """

    feature: UsageFeature
    days: int
    events: int
    errors: int
    distinct_users: int
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None
    avg_latency_ms: Optional[float] = None
    series: list[DashboardUsageDay]
    models: list[DashboardModelRow]
    users: list[DashboardTopUserRow]


class DashboardModelDay(BaseModel):
    """Daily series for the model drill-down.

    A parallel shape to ``DashboardUsageDay`` rather than an extension,
    so the overview schema stays stable: per-day error counts and avg
    latency replace active users. Token fields stay nullable (null =
    "not reported", landmine 2).
    """

    date: datetime
    requests: int
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None
    errors: int
    avg_latency_ms: Optional[float] = None


class DashboardModelKeyModeRow(BaseModel):
    """One key_mode aggregate (app vs byok) for the model drill-down."""

    key_mode: str
    requests: int
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None


class DashboardModelDetailResponse(BaseModel):
    """Drill-down payload for one (provider, model) over the window.

    ``error_rate`` is errors/requests and ``cache_share`` is cached/input;
    the share is null whenever either side was not reported. Model ids
    are only known from usage_events, so zero matching events in the
    window is a 404, not an empty 200.
    """

    provider: str
    model: str
    days: int
    requests: int
    errors: int
    error_rate: float
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None
    cache_share: Optional[float] = None
    avg_latency_ms: Optional[float] = None
    series: list[DashboardModelDay]
    features: list[DashboardFeatureUsage]
    key_modes: list[DashboardModelKeyModeRow]


class DashboardUserDetailResponse(BaseModel):
    """Drill-down payload for one user (or the system sentinel).

    ``is_system`` marks the ``system`` path sentinel (usage_events rows
    with user_id IS NULL — system/background jobs), which is rendered as
    "System / background" and is never a 404 no matter how empty. For a
    real user the endpoint 404s only when the users row itself is
    missing; a real user with zero events is a valid empty state.
    ``series`` reuses DashboardUsageDay — active_users is 1 on days the
    account made at least one call, 0 otherwise. Token fields stay
    nullable: null means "not reported" (landmine 2).
    """

    user_id: Optional[uuid.UUID] = None
    email: Optional[str] = None
    display_name: Optional[str] = None
    is_system: bool
    days: int
    calls: int
    errors: int
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None
    active_days: int
    features_used: int
    series: list[DashboardUsageDay]
    features: list[DashboardFeatureUsage]
    models: list[DashboardModelRow]


# --- copying papers into our storage ---

# login: the owner has to connect the account again. missing: no longer there.
# changed: not the file that was saved. other: anything else, tried three times.
CopyReason = Literal["login", "missing", "changed", "other"]


class CopyProblem(BaseModel):
    reason: CopyReason
    papers: int
    users: int


class FileCopyStatus(BaseModel):
    """Counts only: an admin has no business seeing whose papers they are."""

    configured: bool
    stored: int
    remaining: int
    active: int
    problems: list[CopyProblem]


class FailedJobRead(BaseModel):
    id: int
    kind: str
    # None if the account is gone.
    username: str | None
    failed_at: datetime
    # What went wrong in one line, and where. None if nothing was written down.
    error: str | None
    traceback: str | None
    # False for something that a user asked for and that has to happen.
    can_be_removed: bool


class JobsStatus(BaseModel):
    waiting: int
    # Since when the first of them could have started.
    waiting_since: datetime | None
    running: int
    failed: int
    # The newest ones, if there are many.
    failed_jobs: list[FailedJobRead]


class FileCopyStart(BaseModel):
    scope: Literal["mine", "all"]
