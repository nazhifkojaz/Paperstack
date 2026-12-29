import uuid
from typing import List, Literal, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, get_current_user, get_llm_http_client
from app.constants.colors import DEFAULT_COLOR_LABELS, VALID_ANNOTATION_COLORS
from app.db.models import User, UserApiKey, UserOAuthAccount, UserLLMPreferences
from app.schemas.auth import UserResponse
from app.services.config_service import config_service
from app.services.model_formats import model_formats
from app.services.upstream_models_service import list_upstream_models

router = APIRouter()

PROVIDER_LABELS = {"github": "GitHub", "google": "Google Drive"}


class StorageProviderUpdate(BaseModel):
    storage_provider: str


class ConnectedAccount(BaseModel):
    provider: str
    display_name: str


class ConnectedAccountsResponse(BaseModel):
    accounts: List[ConnectedAccount]


@router.patch("/storage-provider", response_model=UserResponse)
async def update_storage_provider(
    data: StorageProviderUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Switch the active storage backend for the current user.

    Validates that the user has a connected OAuth account for the requested
    provider before updating the preference.
    """
    if data.storage_provider not in ("github", "google"):
        raise HTTPException(
            status_code=400,
            detail="Invalid storage provider. Must be 'github' or 'google'.",
        )

    result = await db.execute(
        select(UserOAuthAccount).where(
            UserOAuthAccount.user_id == current_user.id,
            UserOAuthAccount.provider == data.storage_provider,
            UserOAuthAccount.encrypted_access_token.is_not(None),
        )
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(
            status_code=400,
            detail=f"No {data.storage_provider} account connected. Please log in with {data.storage_provider} first.",
        )

    current_user.storage_provider = data.storage_provider
    db.add(current_user)
    await db.commit()
    await db.refresh(current_user)
    return current_user


@router.get("/connected-accounts", response_model=ConnectedAccountsResponse)
async def get_connected_accounts(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return the list of OAuth providers the user has linked."""
    result = await db.execute(
        select(UserOAuthAccount.provider).where(
            UserOAuthAccount.user_id == current_user.id,
            # The new app's sign-in gives no access to a repo or Drive.
            UserOAuthAccount.encrypted_access_token.is_not(None),
        )
    )
    providers = [row[0] for row in result.all()]

    return ConnectedAccountsResponse(
        accounts=[
            ConnectedAccount(
                provider=p,
                display_name=PROVIDER_LABELS.get(p, p),
            )
            for p in providers
        ]
    )


ModelSource = Literal["paperstack", "openrouter", "opencode-go", "opencode-zen"]

# Each of the user's own sources, the key that pays for it, and (OpenCode) the
# plan that key must reach.
_KEY_FOR_SOURCE = {
    "openrouter": ("openrouter", None),
    "opencode-go": ("opencode", "go"),
    "opencode-zen": ("opencode", "zen"),
}
# Wire provider name whose public model list serves each source.
_LISTING_FOR_SOURCE = {
    "openrouter": "openrouter",
    "opencode-go": "opencode",
    "opencode-zen": "opencode-zen",
}
_SOURCE_NAMES = {
    "openrouter": "OpenRouter",
    "opencode-go": "OpenCode Go",
    "opencode-zen": "OpenCode Zen",
}


class ModelChoice(BaseModel):
    """One pick: who pays, and which model.

    For 'paperstack' a null model means the default, and is read back as the
    default's id; any other source names its model, from that provider's list
    or typed by hand.
    """

    source: ModelSource = "paperstack"
    model: Optional[str] = Field(default=None, min_length=1, max_length=100)


class PickedModel(ModelChoice):
    # The name people see. For the user's own sources, that is the model's id.
    label: str


class LLMPreferencesResponse(BaseModel):
    conversation: PickedModel
    analysis: PickedModel


class LLMPreferencesUpdate(BaseModel):
    """Absent leaves a pick alone; null sends it back to the Paperstack default."""

    conversation: Optional[ModelChoice] = None
    analysis: Optional[ModelChoice] = None


class SourceModel(BaseModel):
    id: str
    # Paperstack: the name people see. Others: the provider's display name.
    label: Optional[str] = None
    description: Optional[str] = None
    # Paperstack only: weight on tokens against the daily credits.
    credit_multiplier: Optional[float] = None
    # Paperstack only: needs the paid tier.
    paid_only: bool = False
    # Whether the provider says it takes tools; decides agent chat. Null: unknown.
    tools: Optional[bool] = None
    # Refused by OpenCode in every format the app speaks; can't be picked.
    unsupported: bool = False
    deprecated: bool = False


class SourceGroup(BaseModel):
    source: ModelSource
    # Whether the user can pick from it: always for Paperstack; for the rest,
    # a connected key that reaches it.
    connected: bool
    # Empty when not connected: the picker shows an invitation instead.
    models: List[SourceModel]
    model_count: int
    error: Optional[str] = None


class ModelSourcesResponse(BaseModel):
    sources: List[SourceGroup]


async def _user_keys(user_id: uuid.UUID, db: AsyncSession) -> dict[str, UserApiKey]:
    rows = (
        (await db.execute(select(UserApiKey).where(UserApiKey.user_id == user_id)))
        .scalars()
        .all()
    )
    return {row.provider: row for row in rows}


def _reaches(keys: dict[str, UserApiKey], source: str) -> bool:
    """Whether the user's keys can pay for a source.

    An OpenCode key's plans are what its last check found. A key stored
    without plans (none should be: keys are checked on save) is trusted for
    both rather than locked out of either.
    """
    provider, plan = _KEY_FOR_SOURCE[source]
    row = keys.get(provider)
    if row is None:
        return False
    return plan is None or row.plans is None or plan in row.plans


def _validate_choice(
    field: str, choice: ModelChoice, tier: str, keys: dict[str, UserApiKey]
) -> None:
    if choice.source == "paperstack":
        if choice.model is None:
            return
        allowed = config_service.selectable_model_ids_for_tier(tier)
        if choice.model not in allowed:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Invalid model for {field}: {choice.model}. "
                    f"Must be one of: {', '.join(sorted(allowed))}"
                ),
            )
        return
    name = _SOURCE_NAMES[choice.source]
    if not choice.model:
        raise HTTPException(status_code=422, detail=f"Pick a {name} model for {field}.")
    if not _reaches(keys, choice.source):
        provider, plan = _KEY_FOR_SOURCE[choice.source]
        detail = (
            f"Connect your {name} key in Settings first."
            if provider not in keys
            else f"Your OpenCode key doesn't reach {name}. Check it again after "
            "adding the plan, or pick another model."
        )
        raise HTTPException(status_code=400, detail=detail)
    if model_formats.is_unsupported(choice.source, choice.model):
        raise HTTPException(
            status_code=422,
            detail=f"{choice.model} can't be used here yet. Pick another model.",
        )


async def _get_or_create_prefs(
    user_id: uuid.UUID, db: AsyncSession
) -> UserLLMPreferences:
    result = await db.execute(
        select(UserLLMPreferences).where(UserLLMPreferences.user_id == user_id)
    )
    prefs = result.scalar_one_or_none()
    if prefs is None:
        prefs = UserLLMPreferences(user_id=user_id)
        db.add(prefs)
        await db.flush()
    return prefs


def _choice(prefs: UserLLMPreferences, field: str, tier: str) -> PickedModel:
    """A saved pick as the picker should show it: always a model.

    A Paperstack pick with no model follows the app-key default (PaperFast
    unless /admin flags another), and is reported as that model, so the picker
    names what will answer. It stays null on file, so a new default in /admin
    still reaches everyone who never picked.

    A Paperstack pick is only checked against the tier when it is written, so
    a model that has since become paid-only (or was removed) can still be on
    file. The request path already serves the default instead, and so does
    this.
    """
    source = getattr(prefs, f"{field}_source")
    model = getattr(prefs, f"{field}_model")
    if source == "paperstack" and (
        model is None or model not in config_service.selectable_model_ids_for_tier(tier)
    ):
        model = config_service.default_model_for("opencode")
    labels = {str(m["id"]): str(m["label"]) for m in config_service.models()}
    label = labels.get(model, model) if source == "paperstack" else model
    return PickedModel(source=source, model=model, label=label)


def _preferences_response(
    prefs: UserLLMPreferences, tier: str
) -> LLMPreferencesResponse:
    return LLMPreferencesResponse(
        conversation=_choice(prefs, "conversation", tier),
        analysis=_choice(prefs, "analysis", tier),
    )


def _paperstack_group() -> SourceGroup:
    models = [
        SourceModel(
            id=str(m["id"]),
            label=str(m["label"]),
            description=str(m["description"]),
            credit_multiplier=float(m.get("credit_multiplier") or 1.0),
            paid_only=m.get("min_tier") == "paid",
            tools=bool(m.get("supports_tools")),
        )
        # Every enabled model, paid-only ones included, so a free user can see
        # what the paid tier adds. Picking one is still refused for them.
        for m in config_service.models()
    ]
    return SourceGroup(
        source="paperstack", connected=True, models=models, model_count=len(models)
    )


@router.get("/model-sources", response_model=ModelSourcesResponse)
async def get_model_sources(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    http_client: httpx.AsyncClient = Depends(get_llm_http_client),
):
    """Everything the model pickers offer, grouped by who pays.

    Paperstack's own models first, then one group per source the user can
    connect. A source without a connected key comes back empty, with the size
    of its list, so the picker can invite the user to connect it. The lists
    are each provider's own, cached for everybody (upstream_models_service).
    """
    keys = await _user_keys(current_user.id, db)
    groups = [_paperstack_group()]
    for source, listing_provider in _LISTING_FOR_SOURCE.items():
        listing = await list_upstream_models(listing_provider, http_client)
        connected = _reaches(keys, source)
        known_bad = model_formats.unsupported_for_source(source)
        groups.append(
            SourceGroup(
                source=source,
                connected=connected,
                models=[
                    SourceModel(
                        id=m.id,
                        label=m.name,
                        tools=m.tools,
                        unsupported=m.id in known_bad,
                        deprecated=m.deprecated,
                    )
                    for m in listing.models
                ]
                if connected
                else [],
                model_count=len(listing.models),
                error=listing.error,
            )
        )
    return ModelSourcesResponse(sources=groups)


@router.get("/llm-preferences", response_model=LLMPreferencesResponse)
async def get_llm_preferences(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return the user's two picks: conversation (chat, explain) and analysis."""
    prefs = await _get_or_create_prefs(current_user.id, db)
    return _preferences_response(prefs, current_user.tier)


@router.patch("/llm-preferences", response_model=LLMPreferencesResponse)
async def update_llm_preferences(
    data: LLMPreferencesUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Change one or both picks.

    Only picks present in the body change. A pick sent as null goes back to
    the Paperstack default.
    """
    updates = data.model_dump(exclude_unset=True)
    keys = await _user_keys(current_user.id, db)
    choices: dict[str, ModelChoice] = {}
    for field in ("conversation", "analysis"):
        if field not in updates:
            continue
        choice = getattr(data, field) or ModelChoice()
        _validate_choice(field, choice, current_user.tier, keys)
        choices[field] = choice

    prefs = await _get_or_create_prefs(current_user.id, db)
    for field, choice in choices.items():
        setattr(prefs, f"{field}_source", choice.source)
        setattr(prefs, f"{field}_model", choice.model)

    await db.commit()
    await db.refresh(prefs)

    return _preferences_response(prefs, current_user.tier)


class ColorLabelsResponse(BaseModel):
    labels: dict[str, str]


class ColorLabelsUpdate(BaseModel):
    labels: dict[str, str]


@router.get("/color-labels", response_model=ColorLabelsResponse)
async def get_color_labels(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    merged = dict(DEFAULT_COLOR_LABELS)
    if current_user.color_labels:
        merged.update(current_user.color_labels)
    return ColorLabelsResponse(labels=merged)


@router.patch("/color-labels", response_model=ColorLabelsResponse)
async def update_color_labels(
    data: ColorLabelsUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    invalid = set(data.labels.keys()) - VALID_ANNOTATION_COLORS
    if invalid:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid color keys: {', '.join(sorted(invalid))}. Must be one of: {', '.join(sorted(VALID_ANNOTATION_COLORS))}",
        )

    current = dict(current_user.color_labels or {})
    current.update(data.labels)
    current_user.color_labels = current
    db.add(current_user)
    await db.commit()
    await db.refresh(current_user)

    merged = dict(DEFAULT_COLOR_LABELS)
    if current_user.color_labels:
        merged.update(current_user.color_labels)
    return ColorLabelsResponse(labels=merged)
