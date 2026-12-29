"""Background jobs look up the key, model and credits themselves when they start."""

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from app.db.models import PdfSummary, User, UserUsageQuota
from app.services import summary_service
from app.services.api_key_service import ApiKeyResolution, api_key_service
from app.services.exceptions import KeyNotConnectedError
from app.services.job_access import JobAccess, JobAccessDenied, resolve_job_access
from app.services.quota_service import quota_service
from tests.fixtures import create_test_pdf


@pytest.fixture
def resolve_to(monkeypatch):
    """Set what the user's pick resolves to."""

    def _set(**kwargs) -> None:
        resolution = ApiKeyResolution(
            **{"provider": "opencode", "api_key": "k", "is_in_house": True, **kwargs}
        )
        monkeypatch.setattr(
            api_key_service, "resolve_for_feature", AsyncMock(return_value=resolution)
        )

    return _set


async def _set_credits(sessions, user: User, millis: int) -> None:
    from datetime import datetime, timezone

    async with sessions() as db:
        db.add(
            UserUsageQuota(
                user_id=user.id,
                credit_balance_millis=millis,
                reset_at=datetime.now(timezone.utc).date(),
            )
        )
        await db.commit()


async def test_our_key_needs_credits(job_sessions, concurrent_user, resolve_to):
    resolve_to()
    await _set_credits(job_sessions, concurrent_user, 0)

    with pytest.raises(JobAccessDenied, match="credit budget exhausted"):
        await resolve_job_access(concurrent_user.id, "summary")


async def test_our_key_with_credits(job_sessions, concurrent_user, resolve_to):
    resolve_to(model="paper-fast")
    await _set_credits(job_sessions, concurrent_user, 1)

    access = await resolve_job_access(concurrent_user.id, "summary")

    assert access == JobAccess(
        provider="opencode",
        api_key="k",
        model="paper-fast",
        key_mode="app",
        user_tier="free",
    )


async def test_the_users_own_key_is_never_gated(
    job_sessions, concurrent_user, resolve_to, monkeypatch
):
    resolve_to(provider="openrouter", is_in_house=False)
    gate = AsyncMock(side_effect=AssertionError("must not be gated"))
    monkeypatch.setattr(quota_service, "check_credits", gate)

    access = await resolve_job_access(concurrent_user.id, "summary")

    assert access.key_mode == "byok"


async def test_the_tier_reaches_the_gate(
    job_sessions, concurrent_user, resolve_to, monkeypatch
):
    # Without this a paid user's jobs are gated on the free budget.
    async with job_sessions() as db:
        (await db.get_one(User, concurrent_user.id)).tier = "paid"
        await db.commit()
    resolve_to()
    gate = AsyncMock()
    monkeypatch.setattr(quota_service, "check_credits", gate)

    await resolve_job_access(concurrent_user.id, "summary")

    assert gate.await_args.kwargs["tier"] == "paid"


async def test_a_disconnected_key_is_explained(
    job_sessions, concurrent_user, monkeypatch
):
    monkeypatch.setattr(
        api_key_service,
        "resolve_for_feature",
        AsyncMock(side_effect=KeyNotConnectedError("openrouter")),
    )

    with pytest.raises(JobAccessDenied, match="Connect it in Settings"):
        await resolve_job_access(concurrent_user.id, "summary")


async def test_a_deleted_user_is_refused(job_sessions):
    with pytest.raises(JobAccessDenied):
        await resolve_job_access(uuid.uuid4(), "summary")


async def test_summary_job_without_credits_fails_its_paper(
    job_sessions, concurrent_user, resolve_to, monkeypatch
):
    """Summarizing a collection stops here once the budget runs out."""
    resolve_to()
    await _set_credits(job_sessions, concurrent_user, 0)
    generate = AsyncMock()
    monkeypatch.setattr(summary_service, "run_generation", generate)
    async with job_sessions() as db:
        pdf = await create_test_pdf(db, user_id=concurrent_user.id)
        db.add(
            PdfSummary(pdf_id=pdf.id, user_id=concurrent_user.id, status="generating")
        )
        await db.commit()

    await summary_service.run_summary_job(pdf.id, concurrent_user.id, MagicMock())

    generate.assert_not_awaited()
    async with job_sessions() as db:
        row = await db.scalar(select(PdfSummary).where(PdfSummary.pdf_id == pdf.id))
    assert row.status == "failed"
    assert "try again tomorrow" in row.error_message
