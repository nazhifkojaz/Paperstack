"""Direct unit tests for ``app.api.deps.resolve_api_key_with_quota``.

This function is the spine of the credit system's pre-flight half: it resolves
the API key, then either gates on the daily credit budget (in-house key) or
returns an unlimited result (user's own BYOK key). It charges nothing — the
deduction happens later, where the token counts are known.
"""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.api.deps import resolve_api_key_with_quota
from app.services.api_key_service import ApiKeyResolution
from app.services.exceptions import ApiKeyNotFoundError, QuotaExhaustedError


def _make_user(tier="free"):
    return SimpleNamespace(id=uuid.uuid4(), tier=tier, role="user")


def _make_db(prefs=None):
    """Minimal AsyncSession double. Only ``execute``/``commit`` are touched."""
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = prefs
    db.execute.return_value = result
    return db


def _make_prefs(model="org/model", source="paperstack", analysis_source=None):
    return SimpleNamespace(
        conversation_model=model,
        analysis_model=model,
        conversation_source=source,
        analysis_source=analysis_source or source,
    )


def _patch_services(monkeypatch, resolver_return=None, resolver_raises=None):
    """Patch the lazily-imported service singletons inside the function."""
    api_key_service = MagicMock()
    quota_service = MagicMock()

    resolver = AsyncMock()
    if resolver_raises is not None:
        resolver.side_effect = resolver_raises
    elif resolver_return is not None:
        resolver.return_value = resolver_return
    api_key_service.resolve_for_chat = resolver
    api_key_service.resolve_for_explain = resolver
    api_key_service.resolve_for_auto_highlight = resolver

    quota_service.unlimited.return_value = SimpleNamespace(
        remaining=-1, unlimited=True, name="unlimited"
    )
    check_result = SimpleNamespace(name="gated", remaining=4_000, unlimited=False)
    quota_service.check_credits = AsyncMock(return_value=check_result)

    monkeypatch.setattr("app.services.api_key_service.api_key_service", api_key_service)
    monkeypatch.setattr("app.services.quota_service.quota_service", quota_service)
    return api_key_service, quota_service, check_result


class TestResolveApiKeyWithQuota:
    async def test_missing_api_key_returns_402(self, monkeypatch):
        # Contract: a missing key is surfaced as 402 so the frontend can show
        # the upgrade/add-key prompt. This mirrors the route-level assertions
        # in test_chat / test_auto_highlight / test_summaries.
        _patch_services(monkeypatch, resolver_raises=ApiKeyNotFoundError("chat"))
        with pytest.raises(HTTPException) as exc:
            await resolve_api_key_with_quota(_make_user(), _make_db(), "chat")
        assert exc.value.status_code == 402

    async def test_quota_exhausted_at_resolve_returns_402(self, monkeypatch):
        _patch_services(
            monkeypatch, resolver_raises=QuotaExhaustedError("chat", remaining=0)
        )
        with pytest.raises(HTTPException) as exc:
            await resolve_api_key_with_quota(_make_user(), _make_db(), "chat")
        assert exc.value.status_code == 402

    async def test_byok_key_skips_the_credit_gate(self, monkeypatch):
        # A user's own key (is_in_house=False) is neither gated nor charged.
        resolution = ApiKeyResolution(
            provider="openrouter", api_key="sk-or-user", is_in_house=False
        )
        _, quota_service, _ = _patch_services(monkeypatch, resolver_return=resolution)

        returned_resolution, quota_result = await resolve_api_key_with_quota(
            _make_user(), _make_db(prefs=_make_prefs()), "chat"
        )

        assert returned_resolution is resolution
        assert quota_result is quota_service.unlimited.return_value
        quota_service.check_credits.assert_not_called()

    async def test_in_house_opencode_gates_and_commits(self, monkeypatch):
        resolution = ApiKeyResolution(
            provider="opencode", api_key="sk-oc-app", is_in_house=True
        )
        _, quota_service, check_result = _patch_services(
            monkeypatch, resolver_return=resolution
        )
        db = _make_db(prefs=_make_prefs())

        _, quota_result = await resolve_api_key_with_quota(_make_user(), db, "chat")

        quota_service.check_credits.assert_awaited_once()
        db.commit.assert_awaited_once()
        assert quota_result is check_result

    async def test_forwards_user_tier_to_quota_service(self, monkeypatch):
        # Without this the paid tier is inert: budgets would resolve against the
        # free allowance for every user, and nothing else would fail loudly.
        resolution = ApiKeyResolution(
            provider="opencode", api_key="sk-oc-app", is_in_house=True
        )
        _, quota_service, _ = _patch_services(monkeypatch, resolver_return=resolution)
        db = _make_db(prefs=_make_prefs())

        await resolve_api_key_with_quota(_make_user(tier="paid"), db, "chat")

        assert quota_service.check_credits.await_args.kwargs["tier"] == "paid"

    async def test_caller_owned_transaction_does_not_commit(self, monkeypatch):
        resolution = ApiKeyResolution(
            provider="opencode", api_key="sk-oc-app", is_in_house=True
        )
        _, quota_service, check_result = _patch_services(
            monkeypatch, resolver_return=resolution
        )
        db = _make_db(prefs=_make_prefs())

        _, quota_result = await resolve_api_key_with_quota(
            _make_user(), db, "summary", commit=False
        )

        quota_service.check_credits.assert_awaited_once()
        db.commit.assert_not_awaited()
        assert quota_result is check_result

    async def test_in_house_quota_exhausted_returns_402_no_commit(self, monkeypatch):
        resolution = ApiKeyResolution(
            provider="opencode", api_key="sk-oc-app", is_in_house=True
        )
        _, quota_service, _ = _patch_services(monkeypatch, resolver_return=resolution)
        quota_service.check_credits = AsyncMock(
            side_effect=QuotaExhaustedError("chat", remaining=0)
        )
        db = _make_db(prefs=_make_prefs())

        with pytest.raises(HTTPException) as exc:
            await resolve_api_key_with_quota(_make_user(), db, "chat")

        assert exc.value.status_code == 402
        db.commit.assert_not_awaited()

    async def test_any_in_house_provider_is_gated(self, monkeypatch):
        # The gate keys off is_in_house alone: every provider served with a
        # server-side key spends the per-user daily budget.
        resolution = ApiKeyResolution(
            provider="openrouter", api_key="sk-or-app", is_in_house=True
        )
        _, quota_service, check_result = _patch_services(
            monkeypatch, resolver_return=resolution
        )

        _, quota_result = await resolve_api_key_with_quota(
            _make_user(), _make_db(prefs=_make_prefs()), "chat"
        )

        assert quota_result is check_result
        quota_service.check_credits.assert_awaited_once()

    async def test_uses_the_features_pick_from_prefs(self, monkeypatch):
        # feature="chat" reads the conversation pick (source and model) and
        # forwards it; the analysis pick is someone else's business.
        resolution = ApiKeyResolution(
            provider="openrouter", api_key="k", is_in_house=False
        )
        api_key_service, _, _ = _patch_services(monkeypatch, resolver_return=resolution)
        user = _make_user()
        db = _make_db(
            prefs=_make_prefs(
                model="org/selected", source="openrouter", analysis_source="paperstack"
            )
        )

        await resolve_api_key_with_quota(user, db, "chat")

        api_key_service.resolve_for_chat.assert_awaited_once()
        _, kwargs = api_key_service.resolve_for_chat.call_args
        assert kwargs["preferred_model"] == "org/selected"
        assert kwargs["source"] == "openrouter"

    async def test_summary_uses_the_analysis_pick(self, monkeypatch):
        resolution = ApiKeyResolution(
            provider="opencode-zen", api_key="k", is_in_house=False
        )
        api_key_service, _, _ = _patch_services(monkeypatch, resolver_return=resolution)
        db = _make_db(
            prefs=_make_prefs(source="paperstack", analysis_source="opencode-zen")
        )

        await resolve_api_key_with_quota(_make_user(), db, "summary")

        _, kwargs = api_key_service.resolve_for_auto_highlight.call_args
        assert kwargs["source"] == "opencode-zen"

    async def test_a_model_known_not_to_work_is_a_409(self, monkeypatch):
        from app.services.exceptions import ModelUnavailableForUser

        _patch_services(
            monkeypatch,
            resolver_raises=ModelUnavailableForUser("opencode-go", "gpt-6-luna"),
        )

        with pytest.raises(HTTPException) as exc:
            await resolve_api_key_with_quota(_make_user(), _make_db(), "chat")

        assert exc.value.status_code == 409
        assert "gpt-6-luna can't be used here yet" in exc.value.detail

    async def test_missing_prefs_defaults_to_paperstack(self, monkeypatch):
        # No UserLLMPreferences row -> preferred_model=None, source="paperstack".
        resolution = ApiKeyResolution(
            provider="openrouter", api_key="k", is_in_house=False
        )
        api_key_service, _, _ = _patch_services(monkeypatch, resolver_return=resolution)

        await resolve_api_key_with_quota(_make_user(), _make_db(prefs=None), "chat")

        _, kwargs = api_key_service.resolve_for_chat.call_args
        assert kwargs["preferred_model"] is None
        assert kwargs["source"] == "paperstack"
