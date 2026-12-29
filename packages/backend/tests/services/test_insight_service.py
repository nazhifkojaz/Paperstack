"""Service-level tests for collection insight generation (Phase 3)."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy import select

from app.db.models import Collection, CollectionInsight, Pdf, PdfCollection, PdfSummary
from app.services import insight_service


class _FakeSessionCtx:
    """Async context manager yielding the shared test session (never closes)."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *_):
        return False


@pytest.mark.asyncio
class TestRunInsight:
    async def _seed_collection(self, db_session, test_user, n=2):
        collection = Collection(
            user_id=test_user.id,
            name="Test Collection",
        )
        db_session.add(collection)
        await db_session.flush()

        pdfs = []
        for i in range(n):
            pdf = Pdf(
                user_id=test_user.id,
                title=f"Paper {i}",
                filename=f"p{i}.pdf",
            )
            db_session.add(pdf)
            await db_session.flush()
            db_session.add(PdfCollection(pdf_id=pdf.id, collection_id=collection.id))
            db_session.add(
                PdfSummary(
                    pdf_id=pdf.id,
                    user_id=test_user.id,
                    status="complete",
                    tldr=f"tldr {i}",
                    method=f"method {i}",
                    result=f"result {i}",
                    key_claims=[f"claim {i}"],
                )
            )
            pdfs.append(pdf)
        await db_session.flush()
        return collection, pdfs

    def _patch_session(self, monkeypatch, db_session):
        monkeypatch.setattr(
            insight_service, "SessionLocal", lambda: _FakeSessionCtx(db_session)
        )
        monkeypatch.setattr(db_session, "commit", db_session.flush)

    async def test_synthesis_complete_resolves_chips(
        self, db_session, test_user, monkeypatch
    ):
        collection, pdfs = await self._seed_collection(db_session, test_user, n=2)
        row = CollectionInsight(
            collection_id=collection.id,
            user_id=test_user.id,
            kind="synthesis",
            status="generating",
        )
        db_session.add(row)
        await db_session.flush()
        self._patch_session(monkeypatch, db_session)

        paper_refs = [
            (pdfs[0].id, "Paper 0", 2020),
            (pdfs[1].id, "Paper 1", 2021),
        ]

        monkeypatch.setattr(
            insight_service.LLMService,
            "generate_collection_synthesis",
            AsyncMock(
                return_value={
                    "synthesis": "These papers relate.",
                    "themes": [
                        {
                            "name": "Theme A",
                            "description": "desc",
                            "paper_indexes": [1, 2],
                        }
                    ],
                }
            ),
        )

        await insight_service.run_insight(
            collection_id=collection.id,
            user_id=test_user.id,
            collection_name="Test Collection",
            kind="synthesis",
            paper_refs=paper_refs,
            total_members=2,
            provider="opencode-go",
            api_key="key",
            model=None,
            llm_client=MagicMock(),
        )

        result = await db_session.execute(
            select(CollectionInsight).where(
                CollectionInsight.collection_id == collection.id,
                CollectionInsight.kind == "synthesis",
            )
        )
        fresh = result.scalar_one()
        assert fresh.status == "complete"
        assert fresh.progress_pct == 100
        assert fresh.payload is not None
        assert fresh.payload["synthesis"] == "These papers relate."
        theme = fresh.payload["themes"][0]
        assert theme["name"] == "Theme A"
        assert len(theme["papers"]) == 2
        assert theme["papers"][0]["pdf_id"] == str(pdfs[0].id)
        # The text calls them [1] and [2].
        assert fresh.payload["papers"] == [
            {"pdf_id": str(pdfs[0].id), "title": "Paper 0"},
            {"pdf_id": str(pdfs[1].id), "title": "Paper 1"},
        ]

    async def test_gaps_complete_resolves_chips(
        self, db_session, test_user, monkeypatch
    ):
        collection, pdfs = await self._seed_collection(db_session, test_user, n=2)
        row = CollectionInsight(
            collection_id=collection.id,
            user_id=test_user.id,
            kind="gaps",
            status="generating",
        )
        db_session.add(row)
        await db_session.flush()
        self._patch_session(monkeypatch, db_session)

        paper_refs = [
            (pdfs[0].id, "Paper 0", 2020),
            (pdfs[1].id, "Paper 1", 2021),
        ]

        monkeypatch.setattr(
            insight_service.LLMService,
            "generate_collection_gaps",
            AsyncMock(
                return_value={
                    "contradictions": [
                        {
                            "title": "Disagree",
                            "description": "desc",
                            "paper_indexes": [1, 2],
                        }
                    ],
                    "gaps": [],
                    "lineages": [],
                }
            ),
        )

        await insight_service.run_insight(
            collection_id=collection.id,
            user_id=test_user.id,
            collection_name="Test Collection",
            kind="gaps",
            paper_refs=paper_refs,
            total_members=2,
            provider="opencode-go",
            api_key="key",
            model=None,
            llm_client=MagicMock(),
        )

        result = await db_session.execute(
            select(CollectionInsight).where(
                CollectionInsight.collection_id == collection.id,
                CollectionInsight.kind == "gaps",
            )
        )
        fresh = result.scalar_one()
        assert fresh.status == "complete"
        assert len(fresh.payload["contradictions"]) == 1
        assert len(fresh.payload["contradictions"][0]["papers"]) == 2

    async def test_parse_failure_marks_failed(self, db_session, test_user, monkeypatch):
        collection, pdfs = await self._seed_collection(db_session, test_user, n=2)
        row = CollectionInsight(
            collection_id=collection.id,
            user_id=test_user.id,
            kind="synthesis",
            status="generating",
            payload={"synthesis": "What it said before."},
        )
        db_session.add(row)
        await db_session.flush()
        self._patch_session(monkeypatch, db_session)

        monkeypatch.setattr(
            insight_service.LLMService,
            "generate_collection_synthesis",
            AsyncMock(side_effect=ValueError("bad json")),
        )

        await insight_service.run_insight(
            collection_id=collection.id,
            user_id=test_user.id,
            collection_name="Test Collection",
            kind="synthesis",
            paper_refs=[(pdfs[0].id, "Paper 0", 2020)],
            total_members=2,
            provider="opencode-go",
            api_key="key",
            model=None,
            llm_client=MagicMock(),
        )

        result = await db_session.execute(
            select(CollectionInsight).where(
                CollectionInsight.collection_id == collection.id,
            )
        )
        fresh = result.scalar_one()
        assert fresh.status == "failed"
        assert fresh.error_message is not None
        assert "couldn't be read" in fresh.error_message
        assert fresh.payload["synthesis"] == "What it said before."

    async def test_skipped_over_cap_counted(self, db_session, test_user, monkeypatch):
        # With the bundle cap below the complete-summary count, the capped-off
        # papers are reported in skipped_over_cap (distinct from no-summary).
        collection, pdfs = await self._seed_collection(db_session, test_user, n=3)
        row = CollectionInsight(
            collection_id=collection.id,
            user_id=test_user.id,
            kind="synthesis",
            status="generating",
        )
        db_session.add(row)
        await db_session.flush()
        self._patch_session(monkeypatch, db_session)
        monkeypatch.setattr(insight_service, "MAX_BUNDLE_PAPERS", 2)

        monkeypatch.setattr(
            insight_service.LLMService,
            "generate_collection_synthesis",
            AsyncMock(return_value={"synthesis": "s", "themes": []}),
        )

        await insight_service.run_insight(
            collection_id=collection.id,
            user_id=test_user.id,
            collection_name="Test Collection",
            kind="synthesis",
            paper_refs=[(p.id, p.title, 2020) for p in pdfs],
            total_members=3,
            provider="opencode-go",
            api_key="key",
            model=None,
            llm_client=MagicMock(),
        )

        fresh = (
            await db_session.execute(
                select(CollectionInsight).where(
                    CollectionInsight.collection_id == collection.id,
                )
            )
        ).scalar_one()
        assert fresh.status == "complete"
        assert fresh.payload["paper_count"] == 2
        assert fresh.payload["skipped_over_cap"] == 1
        assert fresh.payload["skipped_no_summary"] == 0

    async def test_transient_llm_error_retried_once(
        self, db_session, test_user, monkeypatch
    ):
        # A single transport blip is retried and succeeds — no manual re-trigger.
        collection, pdfs = await self._seed_collection(db_session, test_user, n=2)
        row = CollectionInsight(
            collection_id=collection.id,
            user_id=test_user.id,
            kind="synthesis",
            status="generating",
        )
        db_session.add(row)
        await db_session.flush()
        self._patch_session(monkeypatch, db_session)
        monkeypatch.setattr(insight_service, "_INSIGHT_RETRY_DELAY_SECONDS", 0)

        call = AsyncMock(
            side_effect=[
                httpx.ConnectError("blip"),
                {"synthesis": "recovered", "themes": []},
            ]
        )
        monkeypatch.setattr(
            insight_service.LLMService, "generate_collection_synthesis", call
        )

        await insight_service.run_insight(
            collection_id=collection.id,
            user_id=test_user.id,
            collection_name="Test Collection",
            kind="synthesis",
            paper_refs=[(pdfs[0].id, "Paper 0", 2020), (pdfs[1].id, "Paper 1", 2021)],
            total_members=2,
            provider="opencode-go",
            api_key="key",
            model=None,
            llm_client=MagicMock(),
        )

        fresh = (
            await db_session.execute(
                select(CollectionInsight).where(
                    CollectionInsight.collection_id == collection.id,
                )
            )
        ).scalar_one()
        assert call.await_count == 2
        assert fresh.status == "complete"
        assert fresh.payload["synthesis"] == "recovered"

    async def test_persistent_llm_error_marks_failed(
        self, db_session, test_user, monkeypatch
    ):
        # Transport errors on every attempt still fail (after exhausting retries).
        collection, pdfs = await self._seed_collection(db_session, test_user, n=2)
        row = CollectionInsight(
            collection_id=collection.id,
            user_id=test_user.id,
            kind="synthesis",
            status="generating",
        )
        db_session.add(row)
        await db_session.flush()
        self._patch_session(monkeypatch, db_session)
        monkeypatch.setattr(insight_service, "_INSIGHT_RETRY_DELAY_SECONDS", 0)

        call = AsyncMock(side_effect=httpx.ConnectError("down"))
        monkeypatch.setattr(
            insight_service.LLMService, "generate_collection_synthesis", call
        )

        await insight_service.run_insight(
            collection_id=collection.id,
            user_id=test_user.id,
            collection_name="Test Collection",
            kind="synthesis",
            paper_refs=[(pdfs[0].id, "Paper 0", 2020), (pdfs[1].id, "Paper 1", 2021)],
            total_members=2,
            provider="opencode-go",
            api_key="key",
            model=None,
            llm_client=MagicMock(),
        )

        fresh = (
            await db_session.execute(
                select(CollectionInsight).where(
                    CollectionInsight.collection_id == collection.id,
                )
            )
        ).scalar_one()
        assert call.await_count == insight_service._INSIGHT_LLM_ATTEMPTS
        assert fresh.status == "failed"


@pytest.mark.asyncio
class TestMarkCollectionsStaleForPdf:
    """Task 2: shared, user-scoped stale-marking helper."""

    async def test_marks_only_member_collections_and_owning_user(
        self, db_session, test_user, test_user_2
    ):
        pdf = Pdf(user_id=test_user.id, title="P", filename="p.pdf")
        db_session.add(pdf)
        await db_session.flush()

        col_member = Collection(user_id=test_user.id, name="Member")
        col_other = Collection(user_id=test_user.id, name="NonMember")
        db_session.add_all([col_member, col_other])
        await db_session.flush()
        db_session.add(PdfCollection(pdf_id=pdf.id, collection_id=col_member.id))

        # col_member: synthesis owned by test_user, gaps owned by test_user_2
        # (cross-user, must NOT be flipped). col_other: does not contain the pdf.
        owned = CollectionInsight(
            collection_id=col_member.id,
            user_id=test_user.id,
            kind="synthesis",
            status="complete",
            is_stale=False,
        )
        cross_user = CollectionInsight(
            collection_id=col_member.id,
            user_id=test_user_2.id,
            kind="gaps",
            status="complete",
            is_stale=False,
        )
        non_member = CollectionInsight(
            collection_id=col_other.id,
            user_id=test_user.id,
            kind="synthesis",
            status="complete",
            is_stale=False,
        )
        db_session.add_all([owned, cross_user, non_member])
        await db_session.flush()

        await insight_service.mark_collections_stale_for_pdf(
            db_session, pdf.id, test_user.id
        )
        await db_session.flush()

        for row in (owned, cross_user, non_member):
            await db_session.refresh(row)
        assert owned.is_stale is True  # member collection, owning user
        assert cross_user.is_stale is False  # user-scoped out
        assert non_member.is_stale is False  # pdf not a member
