import uuid
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, get_current_user
from app.constants.colors import DEFAULT_COLOR_LABELS, VALID_ANNOTATION_COLORS
from app.db.models import User, UserApiKey, UserOAuthAccount, UserLLMPreferences
from app.schemas.auth import UserResponse
from app.services.config_service import config_service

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


class LLMModelResponse(BaseModel):
    id: str
    label: str
    description: str
    requires_byok: bool = False
    # What a call on this model costs against the daily credit budget, so the
    # picker can say "1x" / "3x" next to the choice. Deliberately the only new
    # field here: upstream_model is an operational detail and must never leave
    # the admin API.
    credit_multiplier: float = 1.0


class LLMModelsListResponse(BaseModel):
    models: List[LLMModelResponse]


class LLMPreferencesResponse(BaseModel):
    conversation_model: Optional[str] = None
    analysis_model: Optional[str] = None
    openrouter_key_mode: Literal["app", "byok"] = "app"


class LLMPreferencesUpdate(BaseModel):
    conversation_model: Optional[str] = None
    analysis_model: Optional[str] = None
    openrouter_key_mode: Literal["app", "byok"] = "app"


MODEL_PREFERENCE_FIELDS = {
    "conversation_model",
    "analysis_model",
}


def _validate_model(value: Optional[str], field: str, tier: str) -> None:
    """Reject a model the caller's tier may not select.

    Validated against exactly what ``get_llm_models`` offered for this tier.
    Filtering the list alone is not enforcement — a user can PATCH a hidden
    model id directly — so both paths call ``models_for_tier`` and must stay in
    agreement or the UI will offer models the API then rejects.
    """
    if value is None:
        return
    allowed = config_service.selectable_model_ids_for_tier(tier)
    if value not in allowed:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Invalid model for {field}: {value}. "
                f"Must be one of: {', '.join(sorted(allowed))}"
            ),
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


async def _has_openrouter_key(user_id: uuid.UUID, db: AsyncSession) -> bool:
    result = await db.execute(
        select(UserApiKey.id).where(
            UserApiKey.user_id == user_id,
            UserApiKey.provider == "openrouter",
        )
    )
    return result.scalar_one_or_none() is not None


def _servable(value: Optional[str], tier: str) -> Optional[str]:
    """A saved model id as the picker should show it.

    A preference is only checked against the tier when it is written, so a
    model that has since become paid-only (or was removed) can still be on
    file. The request path already serves the default instead; reporting null
    here makes the picker say so, rather than showing a blank selection.
    """
    if value is None or value in config_service.selectable_model_ids_for_tier(tier):
        return value
    return None


def _preferences_response(
    prefs: UserLLMPreferences, tier: str
) -> LLMPreferencesResponse:
    return LLMPreferencesResponse(
        conversation_model=_servable(prefs.conversation_model, tier),
        analysis_model=_servable(prefs.analysis_model, tier),
        openrouter_key_mode=prefs.openrouter_key_mode,
    )


def _selected_models(prefs: UserLLMPreferences, updates: dict) -> list[str]:
    selected: list[str] = []
    for field in MODEL_PREFERENCE_FIELDS:
        value = updates.get(field, getattr(prefs, field))
        if value:
            selected.append(value)
    return selected


@router.get("/llm-models", response_model=LLMModelsListResponse)
async def get_llm_models(current_user: User = Depends(get_current_user)):
    """Return the model list this user's tier may select.

    Ordering is the catalog's ``sort_order``, which the admin console controls.
    BYOK models are always included regardless of tier — the user pays the
    provider directly for those.
    """
    return LLMModelsListResponse(
        models=[
            LLMModelResponse(
                id=str(m["id"]),
                label=str(m["label"]),
                description=str(m["description"]),
                requires_byok=bool(m["requires_byok"]),
                credit_multiplier=float(m.get("credit_multiplier") or 1.0),
            )
            for m in config_service.models_for_tier(current_user.tier)
        ]
    )


@router.get("/llm-preferences", response_model=LLMPreferencesResponse)
async def get_llm_preferences(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return the user's current LLM model preferences per feature."""
    prefs = await _get_or_create_prefs(current_user.id, db)
    return _preferences_response(prefs, current_user.tier)


@router.patch("/llm-preferences", response_model=LLMPreferencesResponse)
async def update_llm_preferences(
    data: LLMPreferencesUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update the user's LLM model preferences. Null = use default provider resolution.

    Only fields present in the request body are updated. To reset a field
    to "auto" (default provider resolution), send it as null.
    """
    updates = data.model_dump(exclude_unset=True)
    for field, value in updates.items():
        if field in MODEL_PREFERENCE_FIELDS:
            _validate_model(value, field, current_user.tier)

    prefs = await _get_or_create_prefs(current_user.id, db)
    effective_key_mode = updates.get(
        "openrouter_key_mode",
        prefs.openrouter_key_mode,
    )
    selected_models = _selected_models(prefs, updates)
    byok_model_ids = config_service.byok_model_ids()
    byok_models = [m for m in selected_models if m in byok_model_ids]
    has_openrouter_key = await _has_openrouter_key(current_user.id, db)

    if effective_key_mode == "byok" and not has_openrouter_key:
        raise HTTPException(
            status_code=400,
            detail="OpenRouter API key required for BYOK mode.",
        )

    if effective_key_mode == "app" and byok_models:
        raise HTTPException(
            status_code=400,
            detail="BYOK-only models require BYOK mode.",
        )

    for field, value in updates.items():
        setattr(prefs, field, value)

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
