"""API-level tests for auto-highlight routes."""

import uuid
from httpx import AsyncClient
from sqlalchemy import text
from unittest.mock import AsyncMock, patch

from app.core.config import settings
from app.modules.jobs import AutoHighlight, enqueue
from tests.fixtures import create_test_pdf
from tests.helpers import (
    make_resolve_result as _make_resolve_result,
    queued_jobs,
    setup_http_client_mocks,
)


class TestAutoHighlightQuota:
    async def test_quota_returns_the_default_free_credit_budget(
        self, client: AsyncClient, auth_headers
    ):
        response = await client.get("/v1/auto-highlight/quota", headers=auth_headers)

        assert response.status_code == 200
        data = response.json()
        # One pool, in whole credits — not the five per-feature counters.
        assert data["credits_total"] == settings.QUOTA_CREDITS_DAILY
        assert data["credits_remaining"] == settings.QUOTA_CREDITS_DAILY
        assert "chat_remaining" not in data
        assert data["has_own_key"] is False
        assert data["conversation_source"] == "paperstack"
        assert data["analysis_source"] == "paperstack"

    async def test_quota_requires_auth(self, client: AsyncClient):
        response = await client.get("/v1/auto-highlight/quota")
        assert response.status_code == 401


class TestAutoHighlightAnalyze:
    async def test_analyze_no_api_key_no_quota_returns_402(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        setup_http_client_mocks()

        pdf = await create_test_pdf(
            db_session, user_id=test_user.id, title="Test", filename="test.pdf"
        )
        await db_session.commit()

        with patch(
            "app.api.routes.auto_highlight.resolve_api_key_with_quota",
            new_callable=AsyncMock,
        ) as mock_resolve:
            from fastapi import HTTPException

            mock_resolve.side_effect = HTTPException(
                status_code=402, detail="No API keys available"
            )

            response = await client.post(
                "/v1/auto-highlight/analyze",
                json={
                    "pdf_id": str(pdf.id),
                    "categories": ["findings"],
                    "pages": [],
                    "tier": "quick",
                },
                headers=auth_headers,
            )

            assert response.status_code == 402

    async def test_analyze_requires_auth(self, client: AsyncClient):
        response = await client.post(
            "/v1/auto-highlight/analyze",
            json={
                "pdf_id": str(uuid.uuid4()),
                "categories": ["findings"],
                "pages": [],
                "tier": "quick",
            },
        )
        assert response.status_code == 401

    async def test_analyze_without_quota_returns_402(
        self, client: AsyncClient, auth_headers
    ):
        """Without a stored API key or free quota, /analyze returns 402."""
        setup_http_client_mocks()

        response = await client.post(
            "/v1/auto-highlight/analyze",
            json={
                "pdf_id": str(uuid.uuid4()),
                "categories": ["findings"],
                "pages": [],
                "tier": "quick",
            },
            headers=auth_headers,
        )

        assert response.status_code == 402

    async def test_analyze_creates_pending_cache(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        setup_http_client_mocks()

        pdf = await create_test_pdf(
            db_session, user_id=test_user.id, title="Test", filename="test.pdf"
        )
        await db_session.commit()

        with (
            patch(
                "app.api.routes.auto_highlight.resolve_api_key_with_quota",
                new_callable=AsyncMock,
            ) as mock_resolve,
        ):
            mock_resolve.return_value = _make_resolve_result()

            response = await client.post(
                "/v1/auto-highlight/analyze",
                json={
                    "pdf_id": str(pdf.id),
                    "categories": ["findings"],
                    "pages": [1, 2],
                    "tier": "quick",
                },
                headers=auth_headers,
            )

        assert response.status_code == 202
        data = response.json()
        assert data["from_cache"] is False
        assert data["highlights_count"] == 0
        assert await queued_jobs(db_session) == [f"auto_highlight:{data['cache_id']}"]

        from app.db.models import AutoHighlightCache
        from sqlalchemy import select

        result = await db_session.execute(
            select(AutoHighlightCache).where(AutoHighlightCache.id == data["cache_id"])
        )
        cache = result.scalar_one_or_none()
        assert cache is not None
        assert cache.status == "pending"
        assert cache.pdf_id == pdf.id
        assert cache.user_id == test_user.id
        assert cache.categories == ["findings"]

    async def test_analyze_pending_cache_returns_409(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        setup_http_client_mocks()

        pdf = await create_test_pdf(
            db_session, user_id=test_user.id, title="Test", filename="test.pdf"
        )
        await db_session.commit()

        from app.db.models import AutoHighlightCache

        cache = AutoHighlightCache(
            pdf_id=pdf.id,
            user_id=test_user.id,
            categories=["findings", "methods"],
            pages=[1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
            status="pending",
        )
        db_session.add(cache)
        await db_session.flush()
        await enqueue(
            db_session, AutoHighlight(user_id=test_user.id, cache_id=cache.id)
        )
        await db_session.commit()

        with patch(
            "app.api.routes.auto_highlight.resolve_api_key_with_quota",
            new_callable=AsyncMock,
        ) as mock_resolve:
            response = await client.post(
                "/v1/auto-highlight/analyze",
                json={
                    "pdf_id": str(pdf.id),
                    "categories": ["findings", "methods"],
                    "pages": [],
                    "tier": "quick",
                },
                headers=auth_headers,
            )

        assert response.status_code == 409
        mock_resolve.assert_not_called()

    async def test_analyze_running_cache_returns_409(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        setup_http_client_mocks()

        pdf = await create_test_pdf(
            db_session, user_id=test_user.id, title="Test", filename="test.pdf"
        )
        await db_session.commit()

        from app.db.models import AutoHighlightCache

        cache = AutoHighlightCache(
            pdf_id=pdf.id,
            user_id=test_user.id,
            categories=["findings"],
            pages=[1, 2],
            status="running",
        )
        db_session.add(cache)
        await db_session.flush()
        await enqueue(
            db_session, AutoHighlight(user_id=test_user.id, cache_id=cache.id)
        )
        await db_session.commit()

        with patch(
            "app.api.routes.auto_highlight.resolve_api_key_with_quota",
            new_callable=AsyncMock,
        ) as mock_resolve:
            response = await client.post(
                "/v1/auto-highlight/analyze",
                json={
                    "pdf_id": str(pdf.id),
                    "categories": ["findings"],
                    "pages": [1, 2],
                    "tier": "quick",
                },
                headers=auth_headers,
            )

        assert response.status_code == 409
        mock_resolve.assert_not_called()

    async def _analyze_again(self, client, headers, db_session, user, status, job):
        """Request an analysis that already has a row and a job in some state."""
        setup_http_client_mocks()
        pdf = await create_test_pdf(db_session, user_id=user.id)

        from app.db.models import AutoHighlightCache

        cache = AutoHighlightCache(
            pdf_id=pdf.id,
            user_id=user.id,
            categories=["findings"],
            pages=[1, 2],
            status=status,
        )
        db_session.add(cache)
        await db_session.flush()
        if job is not None:
            await enqueue(db_session, AutoHighlight(user_id=user.id, cache_id=cache.id))
            await db_session.execute(
                text("UPDATE pgqueuer SET status = CAST(:s AS pgqueuer_status)"),
                {"s": job},
            )
        await db_session.commit()

        with patch(
            "app.api.routes.auto_highlight.resolve_api_key_with_quota",
            AsyncMock(return_value=_make_resolve_result()),
        ):
            return await client.post(
                "/v1/auto-highlight/analyze",
                json={
                    "pdf_id": str(pdf.id),
                    "categories": ["findings"],
                    "pages": [1, 2],
                    "tier": "quick",
                },
                headers=headers,
            )

    async def test_analysis_whose_job_was_lost_can_be_run_again(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        """It used to answer 409 until the user cancelled it."""
        response = await self._analyze_again(
            client, auth_headers, db_session, test_user, "running", job=None
        )

        assert response.status_code == 202
        assert len(await queued_jobs(db_session)) == 1

    async def test_cancelled_analysis_still_stopping_returns_409(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        """Starting now would leave two runs writing to the same analysis."""
        response = await self._analyze_again(
            client, auth_headers, db_session, test_user, "cancelled", job="picked"
        )

        assert response.status_code == 409
        assert "still stopping" in response.json()["detail"]

    async def test_cancelled_before_it_started_can_be_run_again(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        response = await self._analyze_again(
            client, auth_headers, db_session, test_user, "cancelled", job="queued"
        )

        assert response.status_code == 202
        assert len(await queued_jobs(db_session)) == 1

    async def test_running_it_again_replaces_the_highlights(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        """It used to fail: the analysis was deleted along with its old set."""
        from app.db.models import AnnotationSet, AutoHighlightCache

        pdf = await create_test_pdf(db_session, user_id=test_user.id, title="Test")
        old = AnnotationSet(pdf_id=pdf.id, user_id=test_user.id, name="Auto")
        db_session.add(old)
        await db_session.flush()
        cache = AutoHighlightCache(
            pdf_id=pdf.id,
            user_id=test_user.id,
            categories=["findings"],
            pages=[1],
            status="complete",
            annotation_set_id=old.id,
        )
        db_session.add(cache)
        await db_session.commit()

        with patch(
            "app.api.routes.auto_highlight.resolve_api_key_with_quota",
            AsyncMock(return_value=_make_resolve_result()),
        ):
            response = await client.post(
                "/v1/auto-highlight/analyze",
                json={"pdf_id": str(pdf.id), "categories": ["findings"], "pages": [1]},
                headers=auth_headers,
            )

        assert response.status_code == 202
        assert response.json()["cache_id"] == str(cache.id)
        await db_session.refresh(cache)
        assert (cache.status, cache.annotation_set_id) == ("pending", None)
        sets = await db_session.scalar(text("SELECT count(*) FROM annotation_sets"))
        assert sets == 0

    async def test_analyze_failed_cache_is_reset(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        setup_http_client_mocks()

        pdf = await create_test_pdf(
            db_session, user_id=test_user.id, title="Test", filename="test.pdf"
        )
        await db_session.commit()

        from app.db.models import AutoHighlightCache

        cache = AutoHighlightCache(
            pdf_id=pdf.id,
            user_id=test_user.id,
            categories=["findings"],
            pages=[1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
            status="failed",
            llm_response={"error": "Setup failed"},
        )
        db_session.add(cache)
        await db_session.commit()

        with (
            patch(
                "app.api.routes.auto_highlight.resolve_api_key_with_quota",
                new_callable=AsyncMock,
            ) as mock_resolve,
        ):
            mock_resolve.return_value = _make_resolve_result()

            response = await client.post(
                "/v1/auto-highlight/analyze",
                json={
                    "pdf_id": str(pdf.id),
                    "categories": ["findings"],
                    "pages": [],
                    "tier": "quick",
                },
                headers=auth_headers,
            )

        assert response.status_code == 202
        assert await queued_jobs(db_session) == [f"auto_highlight:{cache.id}"]
        await db_session.refresh(cache)
        assert cache.status == "pending"
        assert cache.llm_response is None

    async def test_analyze_page_less_than_1_returns_400(
        self, client: AsyncClient, auth_headers
    ):
        setup_http_client_mocks()

        response = await client.post(
            "/v1/auto-highlight/analyze",
            json={
                "pdf_id": str(uuid.uuid4()),
                "categories": ["findings"],
                "pages": [0, 1],
                "tier": "quick",
            },
            headers=auth_headers,
        )

        assert response.status_code == 400
        assert "Page numbers must be >= 1" in response.json()["detail"]

    async def test_analyze_more_than_100_pages_returns_400(
        self, client: AsyncClient, auth_headers
    ):
        setup_http_client_mocks()

        response = await client.post(
            "/v1/auto-highlight/analyze",
            json={
                "pdf_id": str(uuid.uuid4()),
                "categories": ["findings"],
                "pages": list(range(1, 102)),
                "tier": "quick",
            },
            headers=auth_headers,
        )

        assert response.status_code == 400
        assert "100" in response.json()["detail"]


class TestAutoHighlightCache:
    async def test_cache_requires_auth(self, client: AsyncClient):
        response = await client.get(f"/v1/auto-highlight/cache/{uuid.uuid4()}")
        assert response.status_code == 401

    async def test_cache_empty_for_nonexistent_pdf(
        self, client: AsyncClient, auth_headers
    ):
        response = await client.get(
            f"/v1/auto-highlight/cache/{uuid.uuid4()}",
            headers=auth_headers,
        )

        assert response.status_code == 200
        assert response.json() == []

    async def test_delete_cache_requires_auth(self, client: AsyncClient):
        response = await client.delete(f"/v1/auto-highlight/cache/{uuid.uuid4()}")
        assert response.status_code == 401

    async def test_get_cache_entry_success(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        pdf = await create_test_pdf(
            db_session, user_id=test_user.id, title="Test", filename="test.pdf"
        )
        await db_session.commit()

        from app.db.models import AutoHighlightCache

        cache = AutoHighlightCache(
            pdf_id=pdf.id,
            user_id=test_user.id,
            categories=["findings"],
            pages=[1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
            status="complete",
            tier="quick",
            progress_pct=100,
        )
        db_session.add(cache)
        await db_session.commit()

        response = await client.get(
            f"/v1/auto-highlight/cache/entry/{cache.id}",
            headers=auth_headers,
        )

        assert response.status_code == 200
        data = response.json()
        assert data["id"] == str(cache.id)
        assert data["status"] == "complete"
        assert data["categories"] == ["findings"]
        assert data["error_message"] is None

    async def test_get_cache_entry_includes_failure_message(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        pdf = await create_test_pdf(
            db_session, user_id=test_user.id, title="Test", filename="test.pdf"
        )
        await db_session.commit()

        from app.db.models import AutoHighlightCache

        cache = AutoHighlightCache(
            pdf_id=pdf.id,
            user_id=test_user.id,
            categories=["findings"],
            pages=[1, 2],
            status="failed",
            tier="quick",
            progress_pct=100,
            llm_response={"error": "LLM provider is temporarily unavailable."},
        )
        db_session.add(cache)
        await db_session.commit()

        response = await client.get(
            f"/v1/auto-highlight/cache/entry/{cache.id}",
            headers=auth_headers,
        )

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "failed"
        assert data["error_message"] == "LLM provider is temporarily unavailable."

    async def test_cancel_cache_entry_marks_running_analysis_cancelled(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        pdf = await create_test_pdf(
            db_session, user_id=test_user.id, title="Test", filename="test.pdf"
        )
        await db_session.commit()

        from app.db.models import AutoHighlightCache

        cache = AutoHighlightCache(
            pdf_id=pdf.id,
            user_id=test_user.id,
            categories=["findings"],
            pages=[1, 2],
            status="running",
            tier="quick",
            progress_pct=30,
        )
        db_session.add(cache)
        await db_session.commit()

        response = await client.post(
            f"/v1/auto-highlight/cache/entry/{cache.id}/cancel",
            headers=auth_headers,
        )

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "cancelled"
        assert data["progress_pct"] == 100
        assert data["error_message"] == "Analysis cancelled."

        await db_session.refresh(cache)
        assert cache.status == "cancelled"
        assert cache.llm_response == {"error": "Analysis cancelled."}

    async def test_cancelling_can_keep_the_highlights(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        from app.db.models import Annotation, AnnotationSet, AutoHighlightCache

        pdf = await create_test_pdf(db_session, user_id=test_user.id, title="Test")

        async def cancelled(keep: bool, highlights: int) -> bool:
            """Whether the set is still there after cancelling."""
            set_ = AnnotationSet(pdf_id=pdf.id, user_id=test_user.id, name="Auto")
            db_session.add(set_)
            await db_session.flush()
            for _ in range(highlights):
                db_session.add(
                    Annotation(
                        set_id=set_.id, page_number=1, type="highlight", rects=[]
                    )
                )
            cache = AutoHighlightCache(
                pdf_id=pdf.id,
                user_id=test_user.id,
                categories=["findings"],
                pages=[1, int(keep) + 2, highlights + 5],
                status="running",
                annotation_set_id=set_.id,
            )
            db_session.add(cache)
            await db_session.commit()
            response = await client.post(
                f"/v1/auto-highlight/cache/entry/{cache.id}/cancel",
                params={"keep": keep},
                headers=auth_headers,
            )
            assert response.json()["status"] == "cancelled"
            kept = await db_session.scalar(
                text("SELECT count(*) FROM annotation_sets WHERE id = :id"),
                {"id": set_.id},
            )
            return bool(kept)

        assert await cancelled(keep=True, highlights=1)
        assert not await cancelled(keep=False, highlights=1)
        assert not await cancelled(keep=True, highlights=0)

    async def test_cancel_cache_entry_complete_analysis_is_idempotent(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        pdf = await create_test_pdf(
            db_session, user_id=test_user.id, title="Test", filename="test.pdf"
        )
        await db_session.commit()

        from app.db.models import AutoHighlightCache

        cache = AutoHighlightCache(
            pdf_id=pdf.id,
            user_id=test_user.id,
            categories=["findings"],
            pages=[1, 2],
            status="complete",
            tier="quick",
            progress_pct=100,
        )
        db_session.add(cache)
        await db_session.commit()

        response = await client.post(
            f"/v1/auto-highlight/cache/entry/{cache.id}/cancel",
            headers=auth_headers,
        )

        assert response.status_code == 200
        assert response.json()["status"] == "complete"

    async def test_cancel_cache_entry_other_user_returns_404(
        self, client: AsyncClient, auth_headers, db_session, test_user_2
    ):
        pdf = await create_test_pdf(
            db_session, user_id=test_user_2.id, title="Other", filename="other.pdf"
        )
        await db_session.commit()

        from app.db.models import AutoHighlightCache

        cache = AutoHighlightCache(
            pdf_id=pdf.id,
            user_id=test_user_2.id,
            categories=["findings"],
            pages=[1, 2],
            status="running",
        )
        db_session.add(cache)
        await db_session.commit()

        response = await client.post(
            f"/v1/auto-highlight/cache/entry/{cache.id}/cancel",
            headers=auth_headers,
        )

        assert response.status_code == 404

    async def test_get_cache_entry_other_user_returns_404(
        self, client: AsyncClient, auth_headers, db_session, test_user, test_user_2
    ):
        pdf = await create_test_pdf(
            db_session, user_id=test_user_2.id, title="Other", filename="other.pdf"
        )
        await db_session.commit()

        from app.db.models import AutoHighlightCache

        cache = AutoHighlightCache(
            pdf_id=pdf.id,
            user_id=test_user_2.id,
            categories=["findings"],
            pages=[1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
            status="complete",
        )
        db_session.add(cache)
        await db_session.commit()

        response = await client.get(
            f"/v1/auto-highlight/cache/entry/{cache.id}",
            headers=auth_headers,
        )

        assert response.status_code == 404

    async def test_get_cache_entry_not_found_returns_404(
        self, client: AsyncClient, auth_headers
    ):
        response = await client.get(
            f"/v1/auto-highlight/cache/entry/{uuid.uuid4()}",
            headers=auth_headers,
        )

        assert response.status_code == 404
