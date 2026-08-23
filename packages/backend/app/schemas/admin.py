"""Request/response schemas for the admin console."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.services.usage_service import UsageFeature


# --- models ---------------------------------------------------------------


class AdminModelResponse(BaseModel):
    id: uuid.UUID
    model_id: str
    provider: str
    label: str
    description: str
    requires_byok: bool
    enabled: bool
    min_tier: str
    sort_order: int
    is_provider_default: bool
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())


class AdminModelListResponse(BaseModel):
    models: list[AdminModelResponse]


class AdminModelCreate(BaseModel):
    model_id: str = Field(min_length=1, max_length=128)
    provider: Literal["opencode", "openrouter"]
    label: str = Field(min_length=1, max_length=128)
    description: str = ""
    requires_byok: bool = False
    enabled: bool = True
    min_tier: Literal["free", "paid"] = "free"
    sort_order: int = 0
    is_provider_default: bool = False
    model_config = ConfigDict(protected_namespaces=())


class AdminModelUpdate(BaseModel):
    label: Optional[str] = Field(default=None, min_length=1, max_length=128)
    description: Optional[str] = None
    requires_byok: Optional[bool] = None
    enabled: Optional[bool] = None
    min_tier: Optional[Literal["free", "paid"]] = None
    sort_order: Optional[int] = None
    is_provider_default: Optional[bool] = None
    model_config = ConfigDict(protected_namespaces=())


class AdminModelReorder(BaseModel):
    ordered_ids: list[uuid.UUID] = Field(min_length=1)


# --- tiers ----------------------------------------------------------------


class TierQuotaEntry(BaseModel):
    tier: Literal["free", "paid"]
    feature: str
    daily_limit: int = Field(ge=-1, description="-1 means unlimited")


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
    date: datetime
    events: int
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
