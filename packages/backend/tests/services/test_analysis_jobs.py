"""What the worker does with auto-highlight and insight jobs before the LLM work."""

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from sqlalchemy import delete

from app.db.models import (
    Annotation,
    AnnotationSet,
    AutoHighlightCache,
    Collection,
    CollectionInsight,
    PdfCollection,
    PdfSummary,
)
from app.services import auto_highlight_service, insight_service
from app.services.job_access import JobAccess, JobAccessDenied
from tests.fixtures import create_test_pdf

ACCESS = JobAccess(
    provider="opencode",
    api_key="k",
    model="paper-fast",
    key_mode="app",
    user_tier="free",
)


@pytest.fixture
def run_analysis(monkeypatch):
    run = AsyncMock()
    monkeypatch.setattr(auto_highlight_service, "_run_analysis_background", run)
    monkeypatch.setattr(
        auto_highlight_service, "resolve_job_access", AsyncMock(return_value=ACCESS)
    )
    return run


@pytest_asyncio.fixture
async def analysis(job_sessions, concurrent_user):
    """Create an analysis with a status, and read it back."""

    async def _create(status: str, tier: str = "quick") -> uuid.UUID:
        async with job_sessions() as db:
            pdf = await create_test_pdf(db, user_id=concurrent_user.id)
            row = AutoHighlightCache(
                pdf_id=pdf.id,
                user_id=concurrent_user.id,
                categories=["findings"],
                pages=[1, 2],
                status=status,
                tier=tier,
            )
            db.add(row)
            await db.commit()
            return row.id

    return _create


async def _run_and_read(job_sessions, user, cache_id) -> AutoHighlightCache | None:
    await auto_highlight_service.run_auto_highlight_job(cache_id, user.id, MagicMock())
    async with job_sessions() as db:
        return await db.get(AutoHighlightCache, cache_id)


@pytest.mark.parametrize("tier", ["quick", "thorough"])
async def test_a_waiting_analysis_runs_as_requested(
    job_sessions, concurrent_user, analysis, run_analysis, tier
):
    cache_id = await analysis("pending", tier)

    await _run_and_read(job_sessions, concurrent_user, cache_id)

    call = run_analysis.await_args.kwargs
    assert (call["categories"], call["pages"], call["tier"]) == (
        ["findings"],
        [1, 2],
        tier,
    )
    assert (call["api_key"], call["key_mode"]) == ("k", "app")
    auto_highlight_service.resolve_job_access.assert_awaited_once_with(
        concurrent_user.id, f"auto_highlight_{tier}"
    )


async def test_an_interrupted_analysis_is_not_run_and_charged_twice(
    job_sessions, concurrent_user, analysis, run_analysis
):
    cache_id = await analysis("running")

    row = await _run_and_read(job_sessions, concurrent_user, cache_id)

    run_analysis.assert_not_awaited()
    assert row.status == "failed"
    assert "interrupted" in row.llm_response["error"]


async def test_an_interrupted_analysis_keeps_what_it_found(
    job_sessions, concurrent_user, analysis, run_analysis
):
    """It used to stay "running": the row was deleted along with its set."""
    cache_id = await analysis("running", "thorough")
    async with job_sessions() as db:
        row = await db.get(AutoHighlightCache, cache_id)
        set_ = AnnotationSet(pdf_id=row.pdf_id, user_id=concurrent_user.id, name="Auto")
        db.add(set_)
        await db.flush()
        row.annotation_set_id = set_.id
        db.add(Annotation(set_id=set_.id, page_number=1, type="highlight", rects=[]))
        await db.commit()

    row = await _run_and_read(job_sessions, concurrent_user, cache_id)

    assert (row.status, row.annotation_set_id) == ("failed", set_.id)


async def test_a_cancelled_analysis_never_starts(
    job_sessions, concurrent_user, analysis, run_analysis
):
    cache_id = await analysis("cancelled")

    row = await _run_and_read(job_sessions, concurrent_user, cache_id)

    run_analysis.assert_not_awaited()
    assert row.status == "cancelled"


async def test_an_analysis_without_access_says_why(
    job_sessions, concurrent_user, analysis, run_analysis, monkeypatch
):
    monkeypatch.setattr(
        auto_highlight_service,
        "resolve_job_access",
        AsyncMock(side_effect=JobAccessDenied("No credits.")),
    )
    cache_id = await analysis("pending")

    row = await _run_and_read(job_sessions, concurrent_user, cache_id)

    run_analysis.assert_not_awaited()
    assert (row.status, row.llm_response) == ("failed", {"error": "No credits."})


@pytest_asyncio.fixture
async def collection(job_sessions, concurrent_user):
    """A collection waiting for its synthesis: B and A summarized, C not."""
    async with job_sessions() as db:
        collection = Collection(user_id=concurrent_user.id, name="Papers", position=0)
        db.add(collection)
        await db.flush()
        for title in ("B", "A", "C"):
            pdf = await create_test_pdf(
                db, user_id=concurrent_user.id, title=title, filename=f"{title}.pdf"
            )
            db.add(PdfCollection(pdf_id=pdf.id, collection_id=collection.id))
            db.add(
                PdfSummary(
                    pdf_id=pdf.id,
                    user_id=concurrent_user.id,
                    status="complete" if title != "C" else "failed",
                )
            )
        db.add(
            CollectionInsight(
                collection_id=collection.id,
                user_id=concurrent_user.id,
                kind="synthesis",
                status="generating",
            )
        )
        await db.commit()
    return collection


@pytest.fixture
def run_insight(monkeypatch):
    run = AsyncMock()
    monkeypatch.setattr(insight_service, "run_insight", run)
    monkeypatch.setattr(
        insight_service, "resolve_job_access", AsyncMock(return_value=ACCESS)
    )
    return run


async def test_an_insight_reads_the_papers_when_it_starts(
    job_sessions, concurrent_user, collection, run_insight
):
    await insight_service.run_insight_job(
        collection.id, concurrent_user.id, "synthesis", MagicMock()
    )

    call = run_insight.await_args.kwargs
    assert [title for _, title, _ in call["paper_refs"]] == ["A", "B"]
    assert (call["total_members"], call["collection_name"]) == (3, "Papers")


async def test_an_insight_whose_papers_are_gone_fails(
    job_sessions, concurrent_user, collection, run_insight
):
    async with job_sessions() as db:
        await db.execute(delete(PdfSummary))
        await db.commit()

    await insight_service.run_insight_job(
        collection.id, concurrent_user.id, "synthesis", MagicMock()
    )

    run_insight.assert_not_awaited()
    async with job_sessions() as db:
        row = await insight_service._get_insight_row(db, collection.id, "synthesis")
    assert (row.status, row.error_message) == (
        "failed",
        insight_service.TOO_FEW_SUMMARIES,
    )
