"""Bulk summarize gates per paper, not once for the whole run.

The route can no longer cap what it queues: it has no way to know what a
collection of papers will cost before the calls happen. So it queues them all
and ``run_bulk_generation`` re-checks the budget as each paper's turn comes up,
failing the remainder once the pool goes dry.
"""

import uuid
from unittest.mock import AsyncMock, patch

import pytest

from app.services import summary_service
from app.services.exceptions import QuotaExhaustedError


@pytest.fixture
def bulk_calls(monkeypatch):
    """Record which papers actually reached generation, and which failed."""
    generated: list[uuid.UUID] = []
    failed: list[tuple[uuid.UUID, str]] = []

    async def _run_generation(pid, *args, **kwargs):
        generated.append(pid)

    async def _mark_failed(pid, user_id, error):
        failed.append((pid, error))

    monkeypatch.setattr(summary_service, "run_generation", _run_generation)
    monkeypatch.setattr(summary_service, "_mark_failed", _mark_failed)
    # Serialize the fan-out so "the pool ran out on paper N" is deterministic.
    monkeypatch.setattr("app.core.config.settings.SUMMARY_BULK_CONCURRENCY", 1)
    return generated, failed


def _gate(*outcomes):
    """A check_credits stub that plays a scripted sequence of outcomes."""
    calls = list(outcomes)

    async def _check(user_id, db, *, tier="free"):
        result = calls.pop(0) if calls else calls
        if isinstance(result, Exception):
            raise result
        return result

    return AsyncMock(side_effect=_check)


@pytest.mark.asyncio
class TestBulkGenerationGate:
    async def test_run_stops_at_the_paper_the_pool_cannot_cover(self, bulk_calls):
        generated, failed = bulk_calls
        pdf_ids = [uuid.uuid4() for _ in range(4)]

        gate = _gate(None, None, QuotaExhaustedError("daily credit", remaining=0))
        with (
            patch("app.services.summary_service.SessionLocal"),
            patch.object(summary_service.quota_service, "check_credits", gate),
        ):
            await summary_service.run_bulk_generation(
                pdf_ids=pdf_ids,
                user_id=uuid.uuid4(),
                provider="opencode",
                api_key="k",
                model="paper-fast",
                llm_client=None,
                key_mode="app",
            )

        assert generated == pdf_ids[:2]
        assert [pid for pid, _ in failed] == pdf_ids[2:]
        assert all("credit" in msg for _, msg in failed)
        # Once the pool is known dry the run stops asking — the remainder is
        # failed on the cached verdict, not four more round trips.
        assert gate.await_count == 3

    async def test_byok_run_is_never_gated(self, bulk_calls):
        generated, failed = bulk_calls
        pdf_ids = [uuid.uuid4() for _ in range(3)]

        gate = AsyncMock(side_effect=AssertionError("BYOK must not be gated"))
        with (
            patch("app.services.summary_service.SessionLocal"),
            patch.object(summary_service.quota_service, "check_credits", gate),
        ):
            await summary_service.run_bulk_generation(
                pdf_ids=pdf_ids,
                user_id=uuid.uuid4(),
                provider="openrouter",
                api_key="k",
                model=None,
                llm_client=None,
                key_mode="byok",
            )

        assert generated == pdf_ids
        assert failed == []
        gate.assert_not_awaited()

    async def test_a_broken_gate_lets_the_paper_through(self, bulk_calls):
        """Fail-open: a database blip must not silently cancel a whole run."""
        generated, failed = bulk_calls
        pdf_ids = [uuid.uuid4() for _ in range(2)]

        gate = AsyncMock(side_effect=RuntimeError("database down"))
        with (
            patch("app.services.summary_service.SessionLocal"),
            patch.object(summary_service.quota_service, "check_credits", gate),
        ):
            await summary_service.run_bulk_generation(
                pdf_ids=pdf_ids,
                user_id=uuid.uuid4(),
                provider="opencode",
                api_key="k",
                model="paper-fast",
                llm_client=None,
                key_mode="app",
            )

        assert generated == pdf_ids
        assert failed == []

    async def test_the_tier_reaches_the_gate(self, bulk_calls):
        gate = _gate(None)
        with (
            patch("app.services.summary_service.SessionLocal"),
            patch.object(summary_service.quota_service, "check_credits", gate),
        ):
            await summary_service.run_bulk_generation(
                pdf_ids=[uuid.uuid4()],
                user_id=uuid.uuid4(),
                provider="opencode",
                api_key="k",
                model="paper-fast",
                llm_client=None,
                key_mode="app",
                user_tier="paid",
            )

        # Without this a paid user's bulk run is gated on the free budget.
        assert gate.await_args.kwargs["tier"] == "paid"
