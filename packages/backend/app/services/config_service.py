"""Runtime-editable configuration, cached in process.

Three tables back this: ``llm_models`` (the model catalog), ``tier_quotas``
(per-tier daily allowances), and ``app_settings`` (allowlisted runtime knobs).
All three are read on nearly every AI request, and change a few times a month,
so they are cached rather than queried per request.

**Reads are synchronous, refreshes are asynchronous.** That split is deliberate.
The deepest consumers — ``LLMService.call_llm`` and friends — have no database
session and no way to get one, so an async accessor would force a session
parameter through the whole call chain for data that is almost always cached.
Instead the cache is filled from three places, all of which *do* have a session:

* application startup (``lifespan``), so the first request is already warm;
* an explicit ``refresh`` after every admin write, so edits apply immediately;
* a periodic background task, which is the safety net.

The background refresh matters more than it looks. Today the deployment runs a
single uvicorn worker, so the post-write refresh is exact. The moment anyone
adds ``--workers 2`` or a second replica, the other processes never see that
write, and the periodic refresh is the only thing bounding their staleness to
``CACHE_TTL_SECONDS`` instead of forever.

Every read falls back to the built-in catalog in ``app.constants.models`` when
the cache was never filled — an empty table, a database outage at startup, a
unit test that never called ``refresh``. Failing open this way keeps chat
working on a fresh clone; failing closed would present a user with no
selectable models and no explanation.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.models import (
    FALLBACK_DEFAULT_OPENCODE_MODEL,
    FALLBACK_DEFAULT_OPENROUTER_MODEL,
    FALLBACK_OPENCODE_MODELS,
    FALLBACK_OPENROUTER_MODELS,
    ModelEntry,
)
from app.db.models import AppSetting, LLMModelConfig, TierQuota

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 60.0

# Shape returned to callers for one model. Mirrors the built-in catalog entries
# plus the fields only the database carries.
_FALLBACK_PROVIDER_FOR_BYOK = {False: "opencode", True: "openrouter"}

# Providers served on our own keys. They form one pool: a user in app-key mode
# may hold a preference for any of them, and the app-key default is chosen
# from all of them. That is what lets an admin move PaperFast from OpenCode to
# Claude without the default, the one-default rule, or any saved preference
# noticing — the same promise a branded alias already makes for re-pointing
# between models of one provider.
APP_KEY_PROVIDERS = frozenset({"opencode", "anthropic"})


def pool_providers(provider: str) -> frozenset[str]:
    """Every provider in the same key pool as ``provider``."""
    if provider in APP_KEY_PROVIDERS:
        return APP_KEY_PROVIDERS
    return frozenset({provider})


def _fallback_catalog() -> list[ModelEntry]:
    """Built-in catalog in the same shape a database row produces."""
    entries: list[ModelEntry] = []
    for order, entry in enumerate(
        FALLBACK_OPENCODE_MODELS + FALLBACK_OPENROUTER_MODELS
    ):
        requires_byok = bool(entry["requires_byok"])
        provider = _FALLBACK_PROVIDER_FOR_BYOK[requires_byok]
        entries.append(
            {
                **entry,
                "provider": provider,
                "enabled": True,
                "min_tier": "free",
                "sort_order": order,
                "is_provider_default": str(entry["id"])
                in (
                    FALLBACK_DEFAULT_OPENCODE_MODEL,
                    FALLBACK_DEFAULT_OPENROUTER_MODEL,
                ),
            }
        )
    return entries


def _row_to_entry(row: LLMModelConfig) -> ModelEntry:
    return {
        "id": row.model_id,
        "label": row.label,
        "description": row.description,
        "requires_byok": row.requires_byok,
        "supports_tools": row.supports_tools,
        "upstream_model": row.upstream_model,
        "fallback_model": row.fallback_model,
        # Numeric(6,2) arrives as Decimal; the charge path wants a plain float.
        "credit_multiplier": float(row.credit_multiplier),
        "provider": row.provider,
        "enabled": row.enabled,
        "min_tier": row.min_tier,
        "sort_order": row.sort_order,
        "is_provider_default": row.is_provider_default,
    }


class ConfigService:
    """Process-local cache over the runtime configuration tables."""

    def __init__(self) -> None:
        self._models: Optional[list[ModelEntry]] = None
        self._tier_quotas: Optional[dict[tuple[str, str], int]] = None
        self._app_settings: Optional[dict[str, Any]] = None
        self._loaded_at: Optional[float] = None
        # Boot-time value of each key we have overridden, so removing an
        # override restores the environment value instead of leaving the last
        # admin edit stuck in place forever.
        self._original_settings: dict[str, Any] = {}

    # --- refresh -------------------------------------------------------

    async def refresh(self, db: AsyncSession) -> None:
        """Re-read all three tables and replace the cache.

        Replaces rather than clears: a bare invalidation would leave the next
        synchronous read staring at an empty cache and silently serving the
        fallback catalog instead of the admin's just-saved edit.

        Never raises. A failed refresh keeps the previous cache (or the
        fallback, if there was never one) — a database blip must not turn every
        AI request into a 500.
        """
        try:
            model_rows = (
                (
                    await db.execute(
                        select(LLMModelConfig).order_by(
                            LLMModelConfig.sort_order, LLMModelConfig.model_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            quota_rows = (await db.execute(select(TierQuota))).scalars().all()
            setting_rows = (await db.execute(select(AppSetting))).scalars().all()
        except SQLAlchemyError:
            logger.exception(
                "Config refresh failed; keeping previous cache (loaded_at=%s)",
                self._loaded_at,
            )
            return

        # An empty table is not an error — it is a database that has not been
        # seeded yet. Leave _models as None so reads use the built-in catalog.
        self._models = [_row_to_entry(r) for r in model_rows] if model_rows else None
        self._tier_quotas = {(r.tier, r.feature): r.daily_limit for r in quota_rows}
        self._app_settings = {r.key: r.value for r in setting_rows}
        self._loaded_at = time.monotonic()
        self._apply_setting_overrides()
        self._warn_on_costly_default()

    @property
    def catalog_source(self) -> str:
        """Where ``models()`` is answering from: "database" or "builtin".

        Both are legitimate — an unseeded install serves the built-in catalog
        on purpose — but a caller that resolves branded ids needs to be able to
        say which one it read, because only one of them is admin-editable.
        """
        return "database" if self._models is not None else "builtin"

    def _apply_setting_overrides(self) -> None:
        """Push allowlisted overrides onto the live ``settings`` object.

        The alternative — routing every consumer through a resolver — would
        mean touching ~18 read sites across retrieval, graph, and recommender
        code for values that are read constantly and changed rarely. Applying
        them here instead means existing ``settings.X`` reads pick up an admin
        edit with no call-site churn.

        Two properties keep that from being reckless:

        * Only keys in EDITABLE_SETTINGS are ever written, and only after
          passing that key's own type and range validation. A malformed stored
          value is logged and skipped, never applied.
        * Keys with no override are never touched at all, so this cannot
          clobber a value set by anything else (a test monkeypatch, say).
        """
        from app.constants.admin_settings import EDITABLE_SETTINGS
        from app.core.config import settings as app_settings

        overrides = self._app_settings or {}

        for key in list(self._original_settings):
            if key not in overrides:
                setattr(app_settings, key, self._original_settings.pop(key))

        for key, raw in overrides.items():
            spec = EDITABLE_SETTINGS.get(key)
            if spec is None:
                # Stored under a key that is no longer editable — ignore rather
                # than apply something the allowlist no longer vouches for.
                logger.warning("Ignoring stored override for unknown key %r", key)
                continue
            try:
                value = spec.coerce(raw)
            except ValueError:
                logger.warning(
                    "Ignoring invalid stored override %r=%r", key, raw, exc_info=True
                )
                continue
            self._original_settings.setdefault(key, getattr(app_settings, key))
            setattr(app_settings, key, value)

    def _warn_on_costly_default(self) -> None:
        """Warn when the OpenRouter default would bill a real balance.

        A BYOK user who never picked a model gets ``default_model_for
        ("openrouter")`` on *their own* key. The historic default is a ``:free``
        slug precisely so that costs nothing. If the resolved default is a
        metered model instead — because someone flagged one as the provider
        default, or the catalog shifted underneath it — every preference-less
        BYOK user silently starts paying per token.

        Logged once per refresh rather than per request: visible in the
        container logs without drowning them. OpenCode is not checked because
        it bills as a flat subscription, not per token.
        """
        default = self.default_model_for("openrouter")
        if not default.endswith(":free"):
            logger.warning(
                "OpenRouter default model is %r, which is not a ':free' slug. "
                "BYOK users with no model preference will be billed per token "
                "on their own key.",
                default,
            )

    def original_setting_values(self) -> dict[str, Any]:
        """Boot-time values of any keys currently overridden.

        The admin console needs these to show "default: X" next to an override,
        which it cannot read off ``settings`` — that object already carries the
        applied override.
        """
        return dict(self._original_settings)

    def is_stale(self) -> bool:
        if self._loaded_at is None:
            return True
        return (time.monotonic() - self._loaded_at) > CACHE_TTL_SECONDS

    def restore_settings(self) -> None:
        """Put every value this instance overrode back to its boot-time value.

        The override lives on the process-wide ``settings`` object, so it
        outlives the database row it came from — a transaction rollback does
        not undo it. Anything that discards a ConfigService must call this or
        the last applied override leaks into whatever runs next.
        """
        from app.core.config import settings as app_settings

        while self._original_settings:
            key, value = self._original_settings.popitem()
            setattr(app_settings, key, value)

    def reset(self) -> None:
        """Drop the cache entirely. Test helper — production uses refresh."""
        self.restore_settings()
        self.__init__()

    # --- model catalog -------------------------------------------------

    def models(self, *, include_disabled: bool = False) -> list[ModelEntry]:
        catalog = self._models if self._models is not None else _fallback_catalog()
        if include_disabled:
            return list(catalog)
        return [m for m in catalog if m.get("enabled", True)]

    def models_for_tier(self, tier: str) -> list[ModelEntry]:
        """Catalog visible to a tier.

        BYOK models are never gated: the user supplies and pays for the key, so
        withholding them protects nothing. Only app-key models consult min_tier.
        """
        visible = []
        for model in self.models():
            if model.get("requires_byok"):
                visible.append(model)
            elif tier == "paid" or model.get("min_tier", "free") == "free":
                visible.append(model)
        return visible

    def model_ids_for_provider(self, provider: str) -> frozenset[str]:
        return frozenset(
            str(m["id"]) for m in self.models() if m.get("provider") == provider
        )

    def opencode_model_ids(self) -> frozenset[str]:
        return self.model_ids_for_provider("opencode")

    def openrouter_model_ids(self) -> frozenset[str]:
        return self.model_ids_for_provider("openrouter")

    def app_model_ids(self) -> frozenset[str]:
        """Models served on our keys, whichever provider currently serves them."""
        return frozenset(
            str(m["id"])
            for m in self.models()
            if m.get("provider") in APP_KEY_PROVIDERS
        )

    def byok_model_ids(self) -> frozenset[str]:
        """Models that can only be served with the user's own key."""
        return frozenset(str(m["id"]) for m in self.models() if m.get("requires_byok"))

    def all_model_ids(self) -> frozenset[str]:
        return frozenset(str(m["id"]) for m in self.models())

    def selectable_model_ids_for_tier(self, tier: str) -> frozenset[str]:
        return frozenset(str(m["id"]) for m in self.models_for_tier(tier))

    def model_supports_tools(self, model_id: str | None) -> bool:
        """Whether a model id speaks native tool calling.

        Unknown ids (including None) return False: the agent loop must never
        gate on a model the catalog does not vouch for. Synchronous like every
        catalog read — the loop has no session to refresh with.
        """
        return bool(self._entry(model_id, "supports_tools", include_disabled=False))

    def _entry(
        self, model_id: str | None, field: str, *, include_disabled: bool = True
    ) -> Any:
        """One field of a catalog entry, or None when the id is unknown.

        Disabled rows are included by default because translation and pricing
        must still be right for a call already in flight when an admin turns a
        model off — sending the alias raw, or charging it at the wrong weight,
        would be worse than serving the request. Capability gating passes
        ``include_disabled=False``: a disabled model vouches for nothing.
        """
        if not model_id:
            return None
        for model in self.models(include_disabled=include_disabled):
            if str(model["id"]) == model_id:
                return model.get(field)
        return None

    def upstream_model_for(self, model_id: str) -> str:
        """Provider-side id to put on the wire for a catalog id.

        Branded ids (``paper-fast`` and friends) carry an ``upstream_model``;
        everything else — BYOK models, the OpenCode fallback target, a model
        an admin added under its own provider spelling — is already what the
        provider expects and passes straight through. This is the single point
        where branding stops and the provider protocol begins.
        """
        upstream = self._entry(model_id, "upstream_model")
        return str(upstream) if upstream else model_id

    def provider_for(self, model_id: str | None) -> str | None:
        """Which provider serves a catalog id; None for ids with no row.

        Disabled rows are included for the same reason as upstream_model_for:
        a call already in flight must still reach the right provider.
        """
        provider = self._entry(model_id, "provider")
        return str(provider) if provider else None

    def fallback_model_for(self, model_id: str | None) -> str | None:
        """OpenCode upstream to retry a catalog id on, or None for the global one."""
        fallback = self._entry(model_id, "fallback_model")
        return str(fallback) if fallback else None

    def credit_multiplier_for(self, model_id: str | None) -> float:
        """Credit weight for a model id; 1.0 when the catalog has no opinion.

        Unknown ids land here on the fallback-retry path (the fallback model
        has no catalog row by design) and on BYOK models, which are never
        charged at all. Neither should be priced as free *or* as premium, so
        both get the neutral weight.
        """
        multiplier = self._entry(model_id, "credit_multiplier")
        if multiplier is None:
            return 1.0
        try:
            value = float(multiplier)
        except (TypeError, ValueError):
            return 1.0
        return value if value > 0 else 1.0

    def default_model_for(self, provider: str) -> str:
        """Default model id for a provider.

        Order: the catalog row flagged ``is_provider_default``, then the
        built-in default, then any enabled row.

        The built-in has to outrank "first row in the catalog", because
        OpenRouter's historic default is a ``:free`` slug that is deliberately
        held *out* of the selectable catalog. Ranking the catalog first would
        silently promote the first BYOK entry — a paid frontier model — to the
        default for every BYOK user who never picked one.

        Candidates come from the provider's whole key pool: once PaperFast is
        served by Claude it is still the app-key default, asked for as
        ``default_model_for("opencode")`` by every call site.
        """
        pool = pool_providers(provider)
        candidates = [m for m in self.models() if m.get("provider") in pool]
        for model in candidates:
            if model.get("is_provider_default"):
                return str(model["id"])

        builtin = (
            FALLBACK_DEFAULT_OPENCODE_MODEL
            if provider in APP_KEY_PROVIDERS
            else FALLBACK_DEFAULT_OPENROUTER_MODEL
        )
        if provider == "openrouter" or any(str(m["id"]) == builtin for m in candidates):
            return builtin
        # The built-in default was disabled or removed by an admin: name
        # something still enabled rather than a model they turned off.
        return str(candidates[0]["id"]) if candidates else builtin

    # --- tier quotas ---------------------------------------------------

    def tier_quota(self, tier: str, feature: str) -> Optional[int]:
        """Daily allowance, or None to fall back to the env setting."""
        if not self._tier_quotas:
            return None
        return self._tier_quotas.get((tier, feature))

    # --- app settings --------------------------------------------------

    def setting(self, key: str, default: Any = None) -> Any:
        if not self._app_settings:
            return default
        return self._app_settings.get(key, default)


config_service = ConfigService()


async def refresh_config_periodically(
    session_factory: Any,
    interval_seconds: float = CACHE_TTL_SECONDS,
) -> None:
    """Background refresh loop, started from the application lifespan.

    Swallows every per-tick failure: this task must outlive transient database
    errors, because cancelling it silently would strand the cache at whatever
    it last held with nothing to report the problem.
    """
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            async with session_factory() as session:
                await config_service.refresh(session)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Periodic config refresh tick failed")
