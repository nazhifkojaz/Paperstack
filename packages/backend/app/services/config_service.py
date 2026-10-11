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
    FALLBACK_OPENCODE_MODELS,
    ModelEntry,
)
from app.db.models import AppSetting, LLMModelConfig, TierQuota

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 60.0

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
    return [
        {
            **entry,
            "provider": "opencode",
            "enabled": True,
            "min_tier": "free",
            "sort_order": order,
            "is_provider_default": str(entry["id"]) == FALLBACK_DEFAULT_OPENCODE_MODEL,
        }
        for order, entry in enumerate(FALLBACK_OPENCODE_MODELS)
    ]


def _row_to_entry(row: LLMModelConfig) -> ModelEntry:
    return {
        "id": row.model_id,
        "label": row.label,
        "description": row.description,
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
        """Catalog visible to a tier: every model whose min_tier it meets."""
        return [
            model
            for model in self.models()
            if tier == "paid" or model.get("min_tier", "free") == "free"
        ]

    def model_ids_for_provider(self, provider: str) -> frozenset[str]:
        return frozenset(
            str(m["id"]) for m in self.models() if m.get("provider") == provider
        )

    def opencode_model_ids(self) -> frozenset[str]:
        return self.model_ids_for_provider("opencode")

    def app_model_ids(self) -> frozenset[str]:
        """Models served on our keys, whichever provider currently serves them."""
        return frozenset(
            str(m["id"])
            for m in self.models()
            if m.get("provider") in APP_KEY_PROVIDERS
        )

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

    def upstream_supports_tools(self, upstream_id: str | None) -> bool:
        """Whether an enabled catalog row with tools on is served by this id.

        For a user's own OpenCode key, whose model list says nothing about tool
        calling: if one of our models is served by the same upstream id with
        tools on, that verdict came from the smoke script and holds for the
        user's call too. Anything else gets no vouching.
        """
        if not upstream_id:
            return False
        return any(
            m.get("supports_tools")
            and (m.get("upstream_model") or m["id"]) == upstream_id
            for m in self.models()
        )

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

        Unknown ids land here on the fallback-retry path: the fallback model
        has no catalog row by design. It shouldn't be priced as free *or* as
        premium, so it gets the neutral weight. (BYOK calls are never charged.)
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
        """The app-key default model id.

        Order: the catalog row flagged ``is_provider_default``, then the
        built-in default, then any enabled row.

        Candidates come from the whole app-key pool: once PaperFast is served by
        Claude it is still the default, asked for as
        ``default_model_for("opencode")`` by every call site.

        Only the app-key pool has a default. A pick on a user's own key always
        names its model, so asking for one there is a bug, not a lookup.
        """
        if provider not in APP_KEY_PROVIDERS:
            raise ValueError(
                f"no default model for {provider!r}: a pick on a user's own key "
                "names its model"
            )
        candidates = [
            m for m in self.models() if m.get("provider") in APP_KEY_PROVIDERS
        ]
        for model in candidates:
            if model.get("is_provider_default"):
                return str(model["id"])

        builtin = FALLBACK_DEFAULT_OPENCODE_MODEL
        if any(str(m["id"]) == builtin for m in candidates):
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
                # Same cadence and the same reason: a model one worker learned
                # is unsupported reaches the others within one tick.
                from app.services.unsupported_models import unsupported_models

                await unsupported_models.refresh(session)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Periodic config refresh tick failed")
