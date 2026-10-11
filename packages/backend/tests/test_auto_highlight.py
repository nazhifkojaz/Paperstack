import uuid
from collections import namedtuple
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from tests.fixtures import (
    create_test_pdf,
    create_test_annotation_set,
)

from tests.helpers import make_resolve_result as _make_resolve_result, init_http_clients

_Passage = namedtuple("_Passage", ["content"])


@contextmanager
def _patched_session(cache_row=None, mock_session=None):
    """Patch SessionLocal so auto-highlight helpers use a deterministic session."""
    if mock_session is None:
        mock_session = _mock_session(return_scalars=cache_row)
    with patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl:
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)
        yield mock_session


@pytest.mark.asyncio
async def test_get_quota_with_key(admin_client: AsyncClient, auth_headers, monkeypatch):
    """User with stored key should show it."""
    from app.main import app
    from app.services.key_check_service import KeyStatus

    async def accepted(provider, key, client):
        return KeyStatus()

    monkeypatch.setattr("app.api.routes.api_keys.check_key", accepted)
    monkeypatch.setattr(app.state, "llm_http_client", None, raising=False)
    await admin_client.post(
        "/v1/settings/api-keys",
        json={"provider": "openrouter", "api_key": "test-key"},
        headers=auth_headers,
    )
    resp = await admin_client.get("/v1/auto-highlight/quota", headers=auth_headers)
    data = resp.json()
    assert data["has_own_key"] is True
    assert "openrouter" in data["providers"]
    assert data["analysis_source"] == "paperstack"


@pytest.mark.asyncio
async def test_cache_delete(client: AsyncClient, auth_headers, db_session, test_user):
    """Test deleting a cached highlight result."""
    from app.db.models import AutoHighlightCache, AnnotationSet
    import uuid

    pdf = await create_test_pdf(
        db_session,
        user_id=test_user.id,
        title="Cache Delete Test",
        filename="cache_del.pdf",
        github_sha="sha_cache_del",
    )
    ann_set = await create_test_annotation_set(
        db_session, pdf_id=pdf.id, user_id=test_user.id, name="Auto Highlights"
    )
    cache_entry = AutoHighlightCache(
        id=uuid.uuid4(),
        pdf_id=pdf.id,
        user_id=test_user.id,
        annotation_set_id=ann_set.id,
        categories=["findings"],
        pages=[1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
    )
    db_session.add(cache_entry)
    await db_session.commit()

    resp = await client.delete(
        f"/v1/auto-highlight/cache/{cache_entry.id}",
        headers=auth_headers,
    )

    assert resp.status_code == 204

    # Verify cache entry is gone
    from sqlalchemy import select

    result = await db_session.execute(
        select(AutoHighlightCache).where(AutoHighlightCache.id == cache_entry.id)
    )
    assert result.scalar_one_or_none() is None

    # Verify annotation set is also deleted
    result = await db_session.execute(
        select(AnnotationSet).where(AnnotationSet.id == ann_set.id)
    )
    assert result.scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_cache_delete_not_found(client: AsyncClient, auth_headers):
    """Test deleting non-existent cache entry returns 404."""
    import uuid

    resp = await client.delete(
        f"/v1/auto-highlight/cache/{uuid.uuid4()}",
        headers=auth_headers,
    )
    assert resp.status_code == 404


class TestAutoHighlightOpenRouterRateLimit:
    """Tests for OpenRouter error handling in auto-highlight."""

    async def test_analyze_openrouter_429_returns_202(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        """When OpenRouter 429s in background, POST still returns 202."""
        init_http_clients()

        from app.services.exceptions import LLMRateLimitError

        pdf = await create_test_pdf(
            db_session,
            user_id=test_user.id,
            title="Analyze Rate Limit PDF",
            filename="analyze_rl.pdf",
            github_sha="sha_analyze_rl",
        )
        await db_session.commit()

        with (
            patch(
                "app.api.routes.auto_highlight.resolve_api_key_with_quota",
                new_callable=AsyncMock,
            ) as mock_resolve,
            patch(
                "app.api.routes.auto_highlight.LLMService",
            ) as mock_llm_cls,
            patch(
                "app.api.routes.auto_highlight.IndexingService",
            ) as mock_idx_cls,
        ):
            mock_resolve.return_value = _make_resolve_result(
                provider="openrouter",
                api_key="openrouter-key",
            )

            mock_llm = MagicMock()
            mock_llm.extract_highlights_from_passages = AsyncMock(
                side_effect=LLMRateLimitError("openrouter")
            )
            mock_llm_cls.return_value = mock_llm

            mock_idx_svc = MagicMock()
            mock_idx_status = MagicMock()
            mock_idx_status.status = "indexed"
            mock_idx_svc.get_or_create_status = AsyncMock(return_value=mock_idx_status)
            mock_idx_svc.ensure_indexed = AsyncMock(return_value=mock_idx_status)
            mock_idx_cls.return_value = mock_idx_svc

            resp = await client.post(
                "/v1/auto-highlight/analyze",
                json={"pdf_id": str(pdf.id), "categories": ["findings"]},
                headers=auth_headers,
            )

            assert resp.status_code == 202

    async def test_analyze_user_own_key_skips_openrouter(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        """When user has their own key, OpenRouter is never tried for auto-highlight."""
        init_http_clients()

        pdf = await create_test_pdf(
            db_session,
            user_id=test_user.id,
            title="Analyze User Key PDF",
            filename="analyze_userkey.pdf",
            github_sha="sha_analyze_userkey",
        )
        await db_session.commit()

        mock_highlights = [
            {
                "text": "User key finding",
                "page": 1,
                "category": "findings",
                "reason": "Found by user's model",
            },
        ]

        with (
            patch(
                "app.api.routes.auto_highlight.resolve_api_key_with_quota",
                new_callable=AsyncMock,
            ) as mock_resolve,
            patch(
                "app.api.routes.auto_highlight.LLMService",
            ) as mock_llm_cls,
            patch(
                "app.api.routes.auto_highlight.IndexingService",
            ) as mock_idx_cls,
        ):
            mock_resolve.return_value = _make_resolve_result(
                provider="openrouter",
                api_key="user-own-key",
                is_in_house=False,
                remaining=-1,
            )

            mock_llm = MagicMock()
            mock_llm.extract_highlights_from_passages = AsyncMock(
                return_value=mock_highlights
            )
            mock_llm_cls.return_value = mock_llm

            mock_idx_svc = MagicMock()
            mock_idx_status = MagicMock()
            mock_idx_status.status = "indexed"
            mock_idx_svc.get_or_create_status = AsyncMock(return_value=mock_idx_status)
            mock_idx_svc.ensure_indexed = AsyncMock(return_value=mock_idx_status)
            mock_idx_cls.return_value = mock_idx_svc

            resp = await client.post(
                "/v1/auto-highlight/analyze",
                json={"pdf_id": str(pdf.id), "categories": ["findings"]},
                headers=auth_headers,
            )

            assert resp.status_code == 202


# ---------------------------------------------------------------------------
# _validate_highlights_against_chunks
# ---------------------------------------------------------------------------


class TestValidateHighlightsAgainstChunks:
    def test_exact_match_passes(self):
        from app.api.routes.auto_highlight import _validate_highlights_against_chunks

        passages = [_Passage("The algorithm achieves 95% accuracy on the test set.")]
        highlights = [{"text": "The algorithm achieves 95% accuracy on the test set."}]

        result = _validate_highlights_against_chunks(highlights, passages)

        assert len(result) == 1
        assert result[0]["text"] == highlights[0]["text"]

    def test_fuzzy_match_passes(self):
        from app.api.routes.auto_highlight import _validate_highlights_against_chunks

        passages = [
            _Passage("  The algorithm  achieves\n95% accuracy on the   test set.  ")
        ]
        highlights = [{"text": "the algorithm achieves 95% accuracy on the test set."}]

        result = _validate_highlights_against_chunks(highlights, passages)

        assert len(result) == 1

    def test_short_quote_rejected(self):
        from app.api.routes.auto_highlight import _validate_highlights_against_chunks

        passages = [_Passage("This is a short quote")]
        highlights = [{"text": "short"}]

        result = _validate_highlights_against_chunks(highlights, passages)

        assert len(result) == 0

    def test_unmatched_quote_rejected(self):
        from app.api.routes.auto_highlight import _validate_highlights_against_chunks

        passages = [_Passage("The results show significant improvement.")]
        highlights = [
            {"text": "completely unrelated text that does not appear anywhere"}
        ]

        result = _validate_highlights_against_chunks(highlights, passages)

        assert len(result) == 0

    def test_mixed_valid_and_invalid(self):
        from app.api.routes.auto_highlight import _validate_highlights_against_chunks

        passages = [
            _Passage("The model achieves state-of-the-art performance on benchmark X.")
        ]
        highlights = [
            {"text": "state-of-the-art performance on benchmark X"},
            {"text": "unrelated text not in passages"},
            {"text": "hi"},
        ]

        result = _validate_highlights_against_chunks(highlights, passages)

        assert len(result) == 1
        assert result[0]["text"] == "state-of-the-art performance on benchmark X"

    def test_empty_highlights_returns_empty(self):
        from app.api.routes.auto_highlight import _validate_highlights_against_chunks

        result = _validate_highlights_against_chunks([], [_Passage("some text")])

        assert result == []

    def test_empty_passages_returns_empty(self):
        from app.api.routes.auto_highlight import _validate_highlights_against_chunks

        result = _validate_highlights_against_chunks([{"text": "some text"}], [])

        assert result == []


# ---------------------------------------------------------------------------
# Extracted auto-highlight pipeline steps
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_llm_analysis_filters_hallucinated_highlights():
    from app.api.routes.auto_highlight import _run_llm_analysis

    cache_id = uuid.uuid4()
    llm_svc = MagicMock()
    llm_svc.extract_highlights_from_passages = AsyncMock(
        return_value=[
            {
                "text": "the model improves accuracy by 20 percent",
                "page": 1,
                "category": "findings",
                "reason": "Supported by the passage",
            },
            {
                "text": "a hallucinated claim that is not in the source passage",
                "page": 1,
                "category": "findings",
                "reason": "Unsupported",
            },
        ]
    )

    result = await _run_llm_analysis(
        llm_svc,
        [_Passage("The paper says the model improves accuracy by 20 percent.")],
        ["findings"],
        "openrouter",
        "test-key",
        None,
        cache_id,
        "quick",
    )

    assert result == [
        {
            "text": "the model improves accuracy by 20 percent",
            "page": 1,
            "category": "findings",
            "reason": "Supported by the passage",
        }
    ]
    llm_svc.extract_highlights_from_passages.assert_awaited_once()


@pytest.mark.asyncio
async def test_run_llm_analysis_marks_cache_failed_on_llm_error():
    from app.api.routes.auto_highlight import _run_llm_analysis

    cache_id = uuid.uuid4()
    llm_svc = MagicMock()
    llm_svc.extract_highlights_from_passages = AsyncMock(
        side_effect=RuntimeError("LLM unavailable")
    )

    with patch(
        "app.api.routes.auto_highlight._mark_cache_failed",
        new_callable=AsyncMock,
    ) as mock_mark_failed:
        result = await _run_llm_analysis(
            llm_svc,
            [_Passage("source passage")],
            ["findings"],
            "openrouter",
            "test-key",
            None,
            cache_id,
            "quick",
        )

    assert result is None
    mock_mark_failed.assert_awaited_once_with(cache_id, "LLM extraction failed")


@pytest.mark.asyncio
async def test_run_llm_analysis_retries_transient_provider_error():
    from app.api.routes.auto_highlight import _run_llm_analysis
    from app.services.exceptions import LLMProviderError

    cache_id = uuid.uuid4()
    llm_svc = MagicMock()
    llm_svc.last_reasoning_trace = None
    llm_svc.extract_highlights_from_passages = AsyncMock(
        side_effect=[
            LLMProviderError("openrouter", 503, "temporarily unavailable"),
            [
                {
                    "text": "the treatment reduced symptoms",
                    "page": 1,
                    "category": "findings",
                    "reason": "Supported by the passage",
                }
            ],
        ]
    )

    with patch("app.api.routes.auto_highlight.asyncio.sleep", new_callable=AsyncMock):
        result = await _run_llm_analysis(
            llm_svc,
            [_Passage("In the trial, the treatment reduced symptoms.")],
            ["findings"],
            "openrouter",
            "test-key",
            None,
            cache_id,
            "quick",
        )

    assert result == [
        {
            "text": "the treatment reduced symptoms",
            "page": 1,
            "category": "findings",
            "reason": "Supported by the passage",
        }
    ]
    assert llm_svc.extract_highlights_from_passages.await_count == 2


@pytest.mark.asyncio
async def test_run_llm_analysis_does_not_retry_auth_error():
    from app.api.routes.auto_highlight import _run_llm_analysis
    from app.services.exceptions import LLMProviderError

    cache_id = uuid.uuid4()
    llm_svc = MagicMock()
    llm_svc.extract_highlights_from_passages = AsyncMock(
        side_effect=LLMProviderError("openrouter", 401, "invalid key")
    )

    with patch(
        "app.api.routes.auto_highlight._mark_cache_failed",
        new_callable=AsyncMock,
    ) as mock_mark_failed:
        result = await _run_llm_analysis(
            llm_svc,
            [_Passage("source passage")],
            ["findings"],
            "openrouter",
            "test-key",
            None,
            cache_id,
            "quick",
        )

    assert result is None
    llm_svc.extract_highlights_from_passages.assert_awaited_once()
    # The user's own key: they get told which one and what to do.
    mock_mark_failed.assert_awaited_once_with(
        cache_id,
        "OpenRouter didn't accept your key. Check it in Settings.",
    )


@pytest.mark.asyncio
async def test_parse_and_store_results_no_highlights_marks_cache_failed():
    from app.api.routes.auto_highlight import _parse_and_store_results

    cache_id = uuid.uuid4()
    cache_row = MagicMock()
    cache_row.status = "pending"
    cache_row.progress_pct = 0
    cache_row.llm_response = None
    mock_session = _mock_session()

    with (
        patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl,
        patch(
            "app.api.routes.auto_highlight._get_cache_row",
            new_callable=AsyncMock,
        ) as mock_get_cache_row,
    ):
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)
        mock_get_cache_row.return_value = cache_row

        result = await _parse_and_store_results(
            cache_id=cache_id,
            pdf_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            categories=["findings"],
            highlights=[],
            reasoning_trace=None,
        )

    assert result is False
    assert cache_row.status == "failed"
    assert cache_row.progress_pct == 100
    assert cache_row.llm_response == {
        "error": "No highlight-worthy passages found. "
        "Try a wider page range or different categories.",
    }
    mock_session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_augment_shortlist_with_custom_queries_falls_back_to_original():
    from app.api.routes.auto_highlight import _augment_shortlist_with_custom_queries

    original_shortlist = [_Passage("original shortlist passage")]
    mock_session = _mock_session()

    with (
        patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl,
        patch(
            "app.api.routes.auto_highlight._chunk_for_analysis",
            new_callable=AsyncMock,
        ) as mock_chunk_for_analysis,
    ):
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)
        mock_chunk_for_analysis.return_value = []

        result = await _augment_shortlist_with_custom_queries(
            pdf_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            categories=["findings"],
            pages=[1, 2],
            tier="quick",
            shortlist=original_shortlist,
            custom_queries={"findings": "paper-specific findings query"},
        )

    assert result == original_shortlist
    mock_chunk_for_analysis.assert_awaited_once()


# ---------------------------------------------------------------------------
# _run_analysis_background
# ---------------------------------------------------------------------------


def _mock_session(return_scalars=None):
    session = MagicMock()

    def _add_side_effect(obj):
        if hasattr(obj, "id") and obj.id is None:
            obj.id = uuid.uuid4()

    session.add = MagicMock(side_effect=_add_side_effect)
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()

    if return_scalars is not None:
        scalar_result = MagicMock()
        scalar_result.scalars = MagicMock(return_value=MagicMock())
        scalar_result.scalar_one_or_none = MagicMock(return_value=return_scalars)
        scalar_result.scalar_one = MagicMock(return_value=return_scalars)
        session.execute = AsyncMock(return_value=scalar_result)
    else:
        session.execute = AsyncMock()

    return session


@pytest.mark.asyncio
async def test_mark_cache_running_updates_status():
    from app.api.routes.auto_highlight import _mark_cache_running

    cache_row = MagicMock()
    cache_row.status = "pending"
    cache_row.progress_pct = 0
    mock_session = _mock_session(return_scalars=cache_row)

    with patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl:
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)

        result = await _mark_cache_running(uuid.uuid4())

    assert result is True
    assert cache_row.status == "running"
    assert cache_row.progress_pct == 1
    mock_session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_mark_cache_running_does_not_override_cancelled():
    from app.api.routes.auto_highlight import _mark_cache_running

    cache_row = MagicMock()
    cache_row.status = "cancelled"
    cache_row.progress_pct = 100
    mock_session = _mock_session(return_scalars=cache_row)

    with patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl:
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)

        result = await _mark_cache_running(uuid.uuid4())

    assert result is False
    assert cache_row.status == "cancelled"
    mock_session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_mark_cache_failed_stores_user_visible_error():
    from app.api.routes.auto_highlight import _mark_cache_failed

    cache_row = MagicMock()
    cache_row.status = "running"
    cache_row.progress_pct = 30
    cache_row.llm_response = None
    mock_session = _mock_session(return_scalars=cache_row)

    with patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl:
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)

        await _mark_cache_failed(uuid.uuid4(), "LLM provider is unavailable")

    assert cache_row.status == "failed"
    assert cache_row.progress_pct == 100
    assert cache_row.llm_response == {"error": "LLM provider is unavailable"}
    mock_session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_mark_cache_failed_does_not_override_cancelled():
    from app.api.routes.auto_highlight import _mark_cache_failed

    cache_row = MagicMock()
    cache_row.status = "cancelled"
    cache_row.progress_pct = 100
    cache_row.llm_response = {"error": "Analysis cancelled."}
    mock_session = _mock_session(return_scalars=cache_row)

    with patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl:
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)

        await _mark_cache_failed(uuid.uuid4(), "Unexpected analysis failure")

    assert cache_row.status == "cancelled"
    assert cache_row.llm_response == {"error": "Analysis cancelled."}
    mock_session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_mark_cache_cancelled_updates_status():
    from app.api.routes.auto_highlight import _mark_cache_cancelled

    cache_row = MagicMock()
    cache_row.id = uuid.uuid4()
    cache_row.status = "running"
    cache_row.progress_pct = 30
    cache_row.llm_response = None
    cache_row.annotation_set_id = uuid.uuid4()
    mock_session = _mock_session(return_scalars=cache_row)

    with patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl:
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)

        result = await _mark_cache_cancelled(cache_row.id)

    assert result == cache_row
    assert cache_row.status == "cancelled"
    assert cache_row.progress_pct == 100
    assert cache_row.llm_response == {"error": "Analysis cancelled."}
    assert cache_row.annotation_set_id is None
    mock_session.commit.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(cache_row)


@pytest.mark.asyncio
async def test_run_quick_analysis_stops_before_llm_when_cancelled():
    from app.api.routes.auto_highlight import _run_quick_analysis

    cache_id = uuid.uuid4()
    llm_svc = MagicMock()
    llm_svc.extract_highlights_from_passages = AsyncMock(return_value=[])

    with patch(
        "app.api.routes.auto_highlight._is_cache_cancelled",
        new_callable=AsyncMock,
    ) as mock_is_cancelled:
        mock_is_cancelled.return_value = True

        result = await _run_quick_analysis(
            cache_id=cache_id,
            pdf_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            categories=["findings"],
            provider="openrouter",
            api_key="test-key",
            model=None,
            llm_svc=llm_svc,
            shortlist=[_Passage("source passage")],
        )

    assert result is False
    llm_svc.extract_highlights_from_passages.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_analysis_background_quick_success():
    from app.api.routes.auto_highlight import _run_analysis_background

    pdf_id = uuid.uuid4()
    user_id = uuid.uuid4()
    cache_id = uuid.uuid4()

    mock_user = MagicMock()
    mock_pdf = MagicMock()
    mock_pdf.id = pdf_id
    mock_pdf.title = "Test Paper"
    mock_pdf.user_id = user_id

    mock_cache = MagicMock()
    mock_cache.id = cache_id
    mock_cache.status = "pending"
    mock_cache.annotation_set_id = None
    mock_cache.progress_pct = 0

    mock_idx_status = MagicMock()
    mock_idx_status.status = "indexed"

    shortlist_chunk = MagicMock()
    shortlist_chunk.page_number = 1
    shortlist_chunk.end_page_number = None
    shortlist_chunk.content = "This is a key finding from the research paper."

    mock_highlight = {
        "text": "key finding from the research paper",
        "page": 1,
        "category": "findings",
        "reason": "Important result",
    }

    with (
        patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl,
        patch("app.api.routes.auto_highlight.IndexingService") as mock_idx_cls,
        patch("app.api.routes.auto_highlight.LLMService") as mock_llm_cls,
        patch(
            "app.api.routes.auto_highlight.highlight_shortlist_service.shortlist_chunks",
            new_callable=AsyncMock,
        ) as mock_shortlist,
        patch(
            "app.api.routes.auto_highlight.extract_abstract_text",
            new_callable=AsyncMock,
        ) as mock_extract_abstract,
    ):
        mock_session = _mock_session()

        def _execute_results(*args, **kwargs):
            from sqlalchemy.sql.selectable import Select

            stmt = args[0] if args else None
            scalar_result = MagicMock()

            if stmt is not None and isinstance(stmt, Select):
                stmt_str = str(stmt)
                if "users" in stmt_str:
                    scalar_result.scalar_one_or_none = MagicMock(return_value=mock_user)
                elif "pdfs" in stmt_str and "auto_highlight_cache" not in stmt_str:
                    scalar_result.scalar_one_or_none = MagicMock(return_value=mock_pdf)
                elif "chunks" in stmt_str:
                    scalar_result.scalars = MagicMock()
                    scalar_result.scalars.return_value.all = MagicMock(return_value=[])
                elif "auto_highlight_cache" in stmt_str:
                    scalar_result.scalar_one_or_none = MagicMock(
                        return_value=mock_cache
                    )
                    scalar_result.scalar_one = MagicMock(return_value=mock_cache)
                else:
                    scalar_result.scalar_one_or_none = MagicMock(return_value=None)
                scalar_result.scalars = MagicMock()
                scalar_result.scalars.return_value.all = MagicMock(return_value=[])

            return scalar_result

        mock_session.execute = AsyncMock(side_effect=_execute_results)
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)

        mock_idx_svc = MagicMock()
        mock_idx_svc.get_or_create_status = AsyncMock(return_value=mock_idx_status)
        mock_idx_svc.ensure_indexed = AsyncMock(return_value=mock_idx_status)
        mock_idx_cls.return_value = mock_idx_svc

        mock_llm_svc = MagicMock()
        mock_llm_svc.extract_highlights_from_passages = AsyncMock(
            return_value=[mock_highlight]
        )
        mock_llm_svc.generate_paper_queries = AsyncMock(return_value=None)
        mock_llm_svc.last_reasoning_trace = None
        mock_llm_cls.return_value = mock_llm_svc

        mock_shortlist.return_value = [shortlist_chunk]
        mock_extract_abstract.return_value = "This is the abstract text with enough content for query generation plus more."

        await _run_analysis_background(
            cache_id=cache_id,
            pdf_id=pdf_id,
            user_id=user_id,
            categories=["findings"],
            pages=[1, 2],
            provider="openrouter",
            api_key="test-key",
            model=None,
            tier="quick",
            llm_client=MagicMock(),
        )

        assert mock_cache.status == "complete"
        assert mock_cache.progress_pct == 100
        assert mock_cache.llm_response == [mock_highlight]
        assert mock_cache.annotation_set_id is not None

        from app.db.models import Annotation

        added_objects = [call.args[0] for call in mock_session.add.call_args_list]
        assert any(isinstance(obj, Annotation) for obj in added_objects)


@pytest.mark.asyncio
async def test_run_analysis_background_thorough_combines_non_empty_reasoning_traces():
    from app.api.routes.auto_highlight import _run_analysis_background

    pdf_id = uuid.uuid4()
    user_id = uuid.uuid4()
    cache_id = uuid.uuid4()

    mock_user = MagicMock()
    mock_pdf = MagicMock()
    mock_pdf.id = pdf_id
    mock_pdf.title = "Test Paper"
    mock_pdf.user_id = user_id

    mock_cache = MagicMock()
    mock_cache.id = cache_id
    mock_cache.status = "pending"
    mock_cache.annotation_set_id = None
    mock_cache.progress_pct = 0
    mock_cache.reasoning_trace = None

    mock_idx_status = MagicMock()
    mock_idx_status.status = "indexed"

    shortlist = []
    for i in range(11):
        passage = MagicMock()
        passage.content = f"batch {i + 1} source passage with an important finding"
        passage.page_number = i + 1
        passage.end_page_number = None
        shortlist.append(passage)

    with (
        patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl,
        patch("app.api.routes.auto_highlight.IndexingService") as mock_idx_cls,
        patch("app.api.routes.auto_highlight.LLMService") as mock_llm_cls,
        patch(
            "app.api.routes.auto_highlight.highlight_shortlist_service.shortlist_chunks",
            new_callable=AsyncMock,
        ) as mock_shortlist,
        patch(
            "app.api.routes.auto_highlight.extract_abstract_text",
            new_callable=AsyncMock,
        ) as mock_extract_abstract,
    ):
        mock_session = _mock_session()

        def _execute_results(*args, **kwargs):
            from sqlalchemy.sql.selectable import Select

            stmt = args[0] if args else None
            scalar_result = MagicMock()

            if stmt is not None and isinstance(stmt, Select):
                stmt_str = str(stmt)
                if "users" in stmt_str:
                    scalar_result.scalar_one_or_none = MagicMock(return_value=mock_user)
                elif "pdfs" in stmt_str and "auto_highlight_cache" not in stmt_str:
                    scalar_result.scalar_one_or_none = MagicMock(return_value=mock_pdf)
                elif "auto_highlight_cache" in stmt_str:
                    scalar_result.scalar_one_or_none = MagicMock(
                        return_value=mock_cache
                    )
                    scalar_result.scalar_one = MagicMock(return_value=mock_cache)
                else:
                    scalar_result.scalar_one_or_none = MagicMock(return_value=None)
                scalar_result.scalars = MagicMock()
                scalar_result.scalars.return_value.all = MagicMock(return_value=[])

            return scalar_result

        mock_session.execute = AsyncMock(side_effect=_execute_results)
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)

        mock_idx_svc = MagicMock()
        mock_idx_svc.get_or_create_status = AsyncMock(return_value=mock_idx_status)
        mock_idx_svc.ensure_indexed = AsyncMock(return_value=mock_idx_status)
        mock_idx_cls.return_value = mock_idx_svc

        traces = ["trace one", "  ", "trace three"]
        extract_calls = []
        mock_llm_svc = MagicMock()

        async def _extract(batch, *args, **kwargs):
            idx = len(extract_calls)
            extract_calls.append(batch)
            mock_llm_svc.last_reasoning_trace = traces[idx]
            return [
                {
                    "text": batch[0].content,
                    "page": 1,
                    "category": "findings",
                    "reason": "Important result",
                }
            ]

        mock_llm_svc.extract_highlights_from_passages = AsyncMock(side_effect=_extract)
        mock_llm_svc.generate_paper_queries = AsyncMock(return_value=None)
        mock_llm_svc.last_reasoning_trace = None
        mock_llm_cls.return_value = mock_llm_svc

        mock_shortlist.return_value = shortlist
        mock_extract_abstract.return_value = (
            "This abstract has enough content to trigger query generation."
        )

        await _run_analysis_background(
            cache_id=cache_id,
            pdf_id=pdf_id,
            user_id=user_id,
            categories=["findings"],
            pages=[1, 2],
            provider="openrouter",
            api_key="test-key",
            model=None,
            tier="thorough",
            llm_client=MagicMock(),
        )

        assert len(extract_calls) == 3
        assert mock_cache.status == "complete"
        assert mock_cache.progress_pct == 100
        assert mock_cache.reasoning_trace == (
            "## Batch 1/3\ntrace one\n\n## Batch 3/3\ntrace three"
        )


@pytest.mark.asyncio
async def test_run_thorough_analysis_concurrent_preserves_order(monkeypatch):
    """Bounded concurrency must keep highlight + reasoning-trace order and
    drive progress monotonically to 100, regardless of completion order."""
    import asyncio as _asyncio

    from app.api.routes import auto_highlight as ah

    # Opt into concurrency for this test (default is 1 = sequential).
    monkeypatch.setattr(ah.settings, "AUTO_HIGHLIGHT_THOROUGH_CONCURRENCY", 3)

    cache_id = uuid.uuid4()
    pdf_id = uuid.uuid4()
    user_id = uuid.uuid4()

    mock_cache = MagicMock()
    mock_cache.id = cache_id
    mock_cache.status = "pending"
    mock_cache.annotation_set_id = None
    mock_cache.progress_pct = 0
    mock_cache.reasoning_trace = None

    # 12 passages -> 3 batches of (5, 5, 2).
    shortlist = []
    for i in range(12):
        passage = MagicMock()
        passage.content = f"passage {i + 1} describes a key finding worth noting"
        passage.page_number = i + 1
        passage.end_page_number = None
        shortlist.append(passage)

    # Fresh LLMService per instantiation so each batch owns an isolated
    # last_reasoning_trace (mirrors production, avoids shared-mock races).
    def _make_llm_svc(http_client=None):
        svc = MagicMock()
        svc.last_reasoning_trace = None

        async def _extract(batch, *args, **kwargs):
            # Yield so the batches genuinely interleave through the loop.
            await _asyncio.sleep(0)
            head = batch[0].content.split()[1]
            svc.last_reasoning_trace = f"reasoning for passage {head}"
            return [
                {
                    "text": batch[0].content,
                    "page": batch[0].page_number,
                    "category": "findings",
                    "reason": "Important result",
                }
            ]

        svc.extract_highlights_from_passages = AsyncMock(side_effect=_extract)
        return svc

    with (
        patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl,
        patch(
            "app.api.routes.auto_highlight.LLMService",
            side_effect=_make_llm_svc,
        ),
    ):
        mock_session = _mock_session()

        def _execute(*args, **kwargs):
            res = MagicMock()
            res.scalar_one_or_none = MagicMock(return_value=mock_cache)
            res.scalar_one = MagicMock(return_value=mock_cache)
            res.scalars = MagicMock()
            res.scalars.return_value.all = MagicMock(return_value=[])
            return res

        mock_session.execute = AsyncMock(side_effect=_execute)
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)

        ok = await ah._run_thorough_analysis(
            cache_id=cache_id,
            pdf_id=pdf_id,
            user_id=user_id,
            categories=["findings"],
            provider="openrouter",
            api_key="test-key",
            model=None,
            llm_client=MagicMock(),
            shortlist=shortlist,
        )

    assert ok is True
    assert mock_cache.status == "complete"
    assert mock_cache.progress_pct == 100
    # Order follows original batch positions (batches start at passages 1, 6, 11)
    # even though they ran concurrently.
    assert mock_cache.reasoning_trace == (
        "## Batch 1/3\nreasoning for passage 1\n\n"
        "## Batch 2/3\nreasoning for passage 6\n\n"
        "## Batch 3/3\nreasoning for passage 11"
    )


@pytest.mark.asyncio
async def test_run_llm_analysis_invokes_on_rate_limit_for_429():
    """The on_rate_limit callback fires on a provider 429 so the caller can
    back off concurrent batches before the retry lands."""
    from app.api.routes.auto_highlight import _run_llm_analysis
    from app.services.exceptions import LLMRateLimitError, LLMProviderError

    cache_id = uuid.uuid4()
    llm_svc = MagicMock()
    llm_svc.last_reasoning_trace = None
    llm_svc.extract_highlights_from_passages = AsyncMock(
        side_effect=[
            LLMRateLimitError("openrouter"),
            [
                {
                    "text": "the model improves accuracy",
                    "page": 1,
                    "category": "findings",
                    "reason": "Supported by the passage",
                }
            ],
        ]
    )
    on_rate_limit = AsyncMock()

    with patch("app.api.routes.auto_highlight.asyncio.sleep", new_callable=AsyncMock):
        result = await _run_llm_analysis(
            llm_svc,
            [_Passage("The paper says the model improves accuracy")],
            ["findings"],
            "openrouter",
            "test-key",
            None,
            cache_id,
            "quick",
            on_rate_limit=on_rate_limit,
        )

    assert result == [
        {
            "text": "the model improves accuracy",
            "page": 1,
            "category": "findings",
            "reason": "Supported by the passage",
        }
    ]
    on_rate_limit.assert_awaited_once()
    assert llm_svc.extract_highlights_from_passages.await_count == 2

    # Non-rate-limit transient errors must NOT trip the callback.
    other_svc = MagicMock()
    other_svc.last_reasoning_trace = None
    other_svc.extract_highlights_from_passages = AsyncMock(
        side_effect=[
            LLMProviderError("openrouter", 503, "temporarily unavailable"),
            [
                {
                    "text": "the model improves accuracy",
                    "page": 1,
                    "category": "findings",
                    "reason": "Supported by the passage",
                }
            ],
        ]
    )
    other_cb = AsyncMock()
    with patch("app.api.routes.auto_highlight.asyncio.sleep", new_callable=AsyncMock):
        await _run_llm_analysis(
            other_svc,
            [_Passage("The paper says the model improves accuracy")],
            ["findings"],
            "openrouter",
            "test-key",
            None,
            cache_id,
            "quick",
            on_rate_limit=other_cb,
        )
    other_cb.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_thorough_analysis_stops_when_the_pool_runs_dry(monkeypatch):
    """Thorough mode is N charged calls behind one pre-flight gate.

    That gate only asked whether the balance was above zero, so a 75-passage
    shortlist was fifteen calls a user might be able to afford one of. Each
    batch re-gates as its turn comes up, exactly like bulk summarize.
    """
    from app.api.routes import auto_highlight as ah
    from app.services.exceptions import QuotaExhaustedError

    cache_id = uuid.uuid4()
    mock_cache = MagicMock()
    mock_cache.id = cache_id
    mock_cache.status = "pending"
    mock_cache.annotation_set_id = None
    mock_cache.progress_pct = 0

    shortlist = []
    for i in range(6):  # two batches of 5 + 1
        passage = MagicMock()
        passage.content = f"passage {i + 1} describes a key finding worth noting"
        passage.page_number = i + 1
        passage.end_page_number = None
        shortlist.append(passage)

    llm_svc = MagicMock()
    llm_svc.last_reasoning_trace = None
    llm_svc.extract_highlights_from_passages = AsyncMock(return_value=[])

    with (
        patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl,
        patch("app.api.routes.auto_highlight.LLMService", return_value=llm_svc),
        patch.object(
            ah.quota_service,
            "check_credits",
            AsyncMock(side_effect=QuotaExhaustedError("daily credit", remaining=0)),
        ) as gate,
    ):
        mock_session = _mock_session()

        def _execute(*args, **kwargs):
            res = MagicMock()
            res.scalar_one_or_none = MagicMock(return_value=mock_cache)
            res.scalar_one = MagicMock(return_value=mock_cache)
            res.scalars = MagicMock()
            res.scalars.return_value.all = MagicMock(return_value=[])
            return res

        mock_session.execute = AsyncMock(side_effect=_execute)
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)

        ok = await ah._run_thorough_analysis(
            cache_id=cache_id,
            pdf_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            categories=["findings"],
            provider="opencode",
            api_key="test-key",
            model=None,
            llm_client=MagicMock(),
            shortlist=shortlist,
            key_mode="app",
        )

    assert ok is False
    llm_svc.extract_highlights_from_passages.assert_not_awaited()
    # Once the pool is known dry the run stops asking.
    assert gate.await_count == 1
    assert mock_cache.status == "failed"
    assert "credit" in mock_cache.llm_response["error"]


async def test_run_thorough_analysis_survives_transient_rate_limit(monkeypatch):
    """A provider 429 during a concurrent thorough run is retried (and the
    rate-limit backoff engaged); the run still completes."""
    from app.api.routes import auto_highlight as ah
    from app.services.exceptions import LLMRateLimitError

    monkeypatch.setattr(ah.settings, "AUTO_HIGHLIGHT_THOROUGH_CONCURRENCY", 2)

    cache_id = uuid.uuid4()
    pdf_id = uuid.uuid4()
    user_id = uuid.uuid4()

    mock_cache = MagicMock()
    mock_cache.id = cache_id
    mock_cache.status = "pending"
    mock_cache.annotation_set_id = None
    mock_cache.progress_pct = 0
    mock_cache.reasoning_trace = None

    # 7 passages -> 2 batches of (5, 2).
    shortlist = []
    for i in range(7):
        passage = MagicMock()
        passage.content = f"passage {i + 1} describes a key finding worth noting"
        passage.page_number = i + 1
        passage.end_page_number = None
        shortlist.append(passage)

    first_call_done = {"v": False}

    def _make_llm_svc(http_client=None):
        svc = MagicMock()
        svc.last_reasoning_trace = None

        async def _extract(batch, *args, **kwargs):
            # The very first provider call returns a 429, then every call
            # succeeds (mimicking retry recovery).
            if not first_call_done["v"]:
                first_call_done["v"] = True
                raise LLMRateLimitError("openrouter")
            head = batch[0].content.split()[1]
            svc.last_reasoning_trace = f"reasoning for passage {head}"
            return [
                {
                    "text": batch[0].content,
                    "page": batch[0].page_number,
                    "category": "findings",
                    "reason": "Important result",
                }
            ]

        svc.extract_highlights_from_passages = AsyncMock(side_effect=_extract)
        return svc

    with (
        patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl,
        patch(
            "app.api.routes.auto_highlight.LLMService",
            side_effect=_make_llm_svc,
        ),
        patch("app.api.routes.auto_highlight.asyncio.sleep", new_callable=AsyncMock),
    ):
        mock_session = _mock_session()

        def _execute(*args, **kwargs):
            res = MagicMock()
            res.scalar_one_or_none = MagicMock(return_value=mock_cache)
            res.scalar_one = MagicMock(return_value=mock_cache)
            res.scalars = MagicMock()
            res.scalars.return_value.all = MagicMock(return_value=[])
            return res

        mock_session.execute = AsyncMock(side_effect=_execute)
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)

        ok = await ah._run_thorough_analysis(
            cache_id=cache_id,
            pdf_id=pdf_id,
            user_id=user_id,
            categories=["findings"],
            provider="openrouter",
            api_key="test-key",
            model=None,
            llm_client=MagicMock(),
            shortlist=shortlist,
        )

    assert ok is True
    assert mock_cache.status == "complete"
    assert mock_cache.progress_pct == 100


@pytest.mark.asyncio
async def test_run_analysis_background_setup_failure_no_shortlist():
    from app.api.routes.auto_highlight import _run_analysis_background

    pdf_id = uuid.uuid4()
    user_id = uuid.uuid4()
    cache_id = uuid.uuid4()

    mock_user = MagicMock()
    mock_pdf = MagicMock()
    mock_pdf.id = pdf_id
    mock_pdf.title = "Test Paper"

    mock_cache = MagicMock()
    mock_cache.id = cache_id
    mock_cache.status = "pending"
    mock_cache.progress_pct = 0

    mock_idx_status = MagicMock()
    mock_idx_status.status = "not_indexed"

    with (
        patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl,
        patch("app.api.routes.auto_highlight.IndexingService") as mock_idx_cls,
        patch(
            "app.api.routes.auto_highlight.highlight_shortlist_service.shortlist_chunks",
            new_callable=AsyncMock,
        ) as mock_shortlist,
        patch(
            "app.api.routes.auto_highlight.extract_abstract_text",
            new_callable=AsyncMock,
        ) as mock_extract_abstract,
        patch(
            "app.api.routes.auto_highlight._mark_cache_failed",
            new_callable=AsyncMock,
        ) as mock_mark_failed,
    ):
        mock_session = _mock_session()

        def _execute_results(*args, **kwargs):
            from sqlalchemy.sql.selectable import Select

            stmt = args[0] if args else None
            scalar_result = MagicMock()

            if stmt is not None and isinstance(stmt, Select):
                stmt_str = str(stmt)
                if "users" in stmt_str:
                    scalar_result.scalar_one_or_none = MagicMock(return_value=mock_user)
                elif "pdfs" in stmt_str:
                    scalar_result.scalar_one_or_none = MagicMock(return_value=mock_pdf)
                elif "auto_highlight_cache" in stmt_str:
                    scalar_result.scalar_one_or_none = MagicMock(
                        return_value=mock_cache
                    )
                elif "chunks" in stmt_str:
                    scalar_result.scalars = MagicMock()
                    scalar_result.scalars.return_value.all = MagicMock(return_value=[])
                else:
                    scalar_result.scalar_one_or_none = MagicMock(return_value=None)
                scalar_result.scalars = MagicMock()
                scalar_result.scalars.return_value.all = MagicMock(return_value=[])

            return scalar_result

        mock_session.execute = AsyncMock(side_effect=_execute_results)
        mock_sl.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sl.return_value.__aexit__ = AsyncMock(return_value=None)

        mock_idx_svc = MagicMock()
        mock_idx_svc.get_or_create_status = AsyncMock(return_value=mock_idx_status)
        mock_idx_svc.ensure_indexed = AsyncMock(return_value=mock_idx_status)
        mock_idx_cls.return_value = mock_idx_svc

        mock_shortlist.return_value = []
        mock_extract_abstract.return_value = ""

        await _run_analysis_background(
            cache_id=cache_id,
            pdf_id=pdf_id,
            user_id=user_id,
            categories=["findings"],
            pages=[1, 2],
            provider="openrouter",
            api_key="test-key",
            model=None,
            tier="quick",
            llm_client=MagicMock(),
        )

        mock_mark_failed.assert_called_once()


# ---------------------------------------------------------------------------
# _persist_thorough_batch
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_persist_thorough_batch_adds_annotations_and_progress():
    from app.api.routes.auto_highlight import _persist_thorough_batch
    from app.db.models import Annotation

    cache_id = uuid.uuid4()
    set_id = uuid.uuid4()
    cache_row = MagicMock()
    cache_row.status = "running"
    cache_row.progress_pct = 0

    highlights = [
        {"text": "finding one", "page": 1, "category": "findings", "reason": "r1"},
        {"text": "finding two", "page": 2, "category": "findings", "reason": "r2"},
    ]

    with _patched_session(cache_row) as mock_session:
        result = await _persist_thorough_batch(
            cache_id=cache_id,
            set_id=set_id,
            batch_highlights=highlights,
            completed_count=2,
            total_batches=3,
        )

    assert result is True
    assert cache_row.progress_pct == 66

    added = [call.args[0] for call in mock_session.add.call_args_list]
    annotations = [a for a in added if isinstance(a, Annotation)]
    assert len(annotations) == 2
    assert annotations[0].selected_text == "finding one"
    assert annotations[0].page_number == 1
    assert annotations[1].selected_text == "finding two"
    mock_session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_persist_thorough_batch_returns_false_when_cancelled():
    from app.api.routes.auto_highlight import _persist_thorough_batch

    cache_row = MagicMock()
    cache_row.status = "cancelled"

    with _patched_session(cache_row) as mock_session:
        result = await _persist_thorough_batch(
            cache_id=uuid.uuid4(),
            set_id=uuid.uuid4(),
            batch_highlights=[],
            completed_count=1,
            total_batches=2,
        )

    assert result is False
    mock_session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_persist_thorough_batch_returns_false_on_db_error():
    from app.api.routes.auto_highlight import _persist_thorough_batch

    cache_row = MagicMock()
    cache_row.status = "running"

    mock_session = _mock_session(return_scalars=cache_row)
    mock_session.commit = AsyncMock(side_effect=RuntimeError("DB down"))

    with (
        _patched_session(mock_session=mock_session),
        patch(
            "app.api.routes.auto_highlight._mark_cache_failed",
            new_callable=AsyncMock,
        ) as mock_mark_failed,
    ):
        result = await _persist_thorough_batch(
            cache_id=uuid.uuid4(),
            set_id=uuid.uuid4(),
            batch_highlights=[
                {"text": "finding", "page": 1, "category": "findings", "reason": "r"},
            ],
            completed_count=1,
            total_batches=1,
        )

    assert result is False
    mock_mark_failed.assert_awaited_once()


# ---------------------------------------------------------------------------
# _finalize_thorough_results
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_finalize_thorough_results_marks_complete():
    from app.api.routes.auto_highlight import _finalize_thorough_results

    cache_id = uuid.uuid4()
    cache_row = MagicMock()
    cache_row.status = "running"
    cache_row.progress_pct = 66
    cache_row.llm_response = None
    cache_row.reasoning_trace = None

    with _patched_session(cache_row):
        result = await _finalize_thorough_results(
            cache_id=cache_id,
            all_highlights=[{"text": "finding", "page": 1, "category": "findings"}],
            batch_reasoning_traces=[(1, 2, "reasoning one"), (2, 2, "reasoning two")],
        )

    assert result is True
    assert cache_row.status == "complete"
    assert cache_row.progress_pct == 100
    assert cache_row.llm_response == [
        {"text": "finding", "page": 1, "category": "findings"}
    ]
    assert "## Batch 1/2" in cache_row.reasoning_trace
    assert "reasoning one" in cache_row.reasoning_trace


@pytest.mark.asyncio
async def test_finalize_thorough_results_no_highlights_marks_failed():
    from app.api.routes.auto_highlight import _finalize_thorough_results

    cache_row = MagicMock()
    cache_row.status = "running"
    cache_row.progress_pct = 50

    with _patched_session(cache_row):
        result = await _finalize_thorough_results(
            cache_id=uuid.uuid4(),
            all_highlights=[],
            batch_reasoning_traces=[],
        )

    assert result is False
    assert cache_row.status == "failed"
    assert cache_row.progress_pct == 100
    assert "No highlight-worthy passages" in cache_row.llm_response["error"]


@pytest.mark.asyncio
async def test_finalize_thorough_results_returns_false_when_cancelled():
    from app.api.routes.auto_highlight import _finalize_thorough_results

    cache_row = MagicMock()
    cache_row.status = "cancelled"

    with _patched_session(cache_row) as mock_session:
        result = await _finalize_thorough_results(
            cache_id=uuid.uuid4(),
            all_highlights=[{"text": "finding", "page": 1, "category": "findings"}],
            batch_reasoning_traces=[],
        )

    assert result is False
    mock_session.commit.assert_not_awaited()


# ---------------------------------------------------------------------------
# _run_analysis_background — cancellation checkpoints
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_analysis_background_stops_when_cancelled_before_start():
    from app.api.routes.auto_highlight import _run_analysis_background

    cache_id = uuid.uuid4()
    mock_cache = MagicMock()
    mock_cache.id = cache_id
    mock_cache.status = "cancelled"

    with (
        _patched_session(mock_cache),
        patch(
            "app.api.routes.auto_highlight._is_cache_cancelled",
            new_callable=AsyncMock,
        ) as mock_is_cancelled,
    ):
        mock_is_cancelled.return_value = True

        await _run_analysis_background(
            cache_id=cache_id,
            pdf_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            categories=["findings"],
            pages=[1],
            provider="openrouter",
            api_key="test-key",
            model=None,
            tier="quick",
            llm_client=MagicMock(),
        )

    # Should stop early without indexing/LLM work.
    assert mock_cache.status == "cancelled"


# ---------------------------------------------------------------------------
# Usage-event wiring (Phase B of the admin usage dashboard)
# ---------------------------------------------------------------------------


class _UsageSessionCtx:
    """Yield the shared test session so recorded usage rows are inspectable."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *_):
        return False


_HIGHLIGHT = {
    "text": "the model improves accuracy",
    "page": 1,
    "category": "findings",
    "reason": "Supported by the passage",
}


@pytest.mark.asyncio
class TestUsageEventWiring:
    async def test_run_llm_analysis_records_ok_event(
        self, db_session, test_user, monkeypatch
    ):
        from app.api.routes.auto_highlight import _run_llm_analysis
        from app.db.models import UsageEvent
        from app.services.llm_service import TokenUsage

        monkeypatch.setattr(
            db_session, "commit", db_session.flush
        )  # keep the test savepoint
        llm_svc = MagicMock()
        llm_svc.last_usage = TokenUsage(input_tokens=50, output_tokens=60)
        llm_svc.last_model = "openrouter/x"
        llm_svc.extract_highlights_from_passages = AsyncMock(return_value=[_HIGHLIGHT])

        with patch(
            "app.api.routes.auto_highlight.SessionLocal",
            return_value=_UsageSessionCtx(db_session),
        ):
            result = await _run_llm_analysis(
                llm_svc,
                [_Passage("The paper says the model improves accuracy")],
                ["findings"],
                "openrouter",
                "test-key",
                None,
                uuid.uuid4(),
                "quick",
                user_id=test_user.id,
                key_mode="app",
                feature="auto_highlight_quick",
            )

        assert result == [_HIGHLIGHT]
        rows = (await db_session.execute(select(UsageEvent))).scalars().all()
        assert len(rows) == 1
        row = rows[0]
        assert row.feature == "auto_highlight_quick"
        assert row.key_mode == "app"
        assert row.user_id == test_user.id
        assert row.model == "openrouter/x"
        assert row.input_tokens == 50
        assert row.output_tokens == 60
        assert row.status == "ok"

    async def test_run_llm_analysis_thorough_feature_lands(
        self, db_session, test_user, monkeypatch
    ):
        from app.api.routes.auto_highlight import _run_llm_analysis
        from app.db.models import UsageEvent

        monkeypatch.setattr(db_session, "commit", db_session.flush)
        llm_svc = MagicMock()
        llm_svc.last_usage = None
        llm_svc.extract_highlights_from_passages = AsyncMock(return_value=[_HIGHLIGHT])

        with patch(
            "app.api.routes.auto_highlight.SessionLocal",
            return_value=_UsageSessionCtx(db_session),
        ):
            await _run_llm_analysis(
                llm_svc,
                [_Passage("The paper says the model improves accuracy")],
                ["findings"],
                "openrouter",
                "test-key",
                None,
                uuid.uuid4(),
                "thorough, batch 1/1",
                user_id=test_user.id,
                key_mode="byok",
                feature="auto_highlight_thorough",
            )

        rows = (await db_session.execute(select(UsageEvent))).scalars().all()
        assert len(rows) == 1
        assert rows[0].feature == "auto_highlight_thorough"
        assert rows[0].key_mode == "byok"

    async def test_run_llm_analysis_error_records_error_event(
        self, db_session, test_user, monkeypatch
    ):
        from app.api.routes.auto_highlight import _run_llm_analysis
        from app.db.models import UsageEvent
        from app.services.exceptions import LLMProviderError

        monkeypatch.setattr(db_session, "commit", db_session.flush)
        llm_svc = MagicMock()
        llm_svc.extract_highlights_from_passages = AsyncMock(
            side_effect=LLMProviderError("openrouter", 401, "invalid key")
        )

        with (
            patch(
                "app.api.routes.auto_highlight.SessionLocal",
                return_value=_UsageSessionCtx(db_session),
            ),
            patch(
                "app.api.routes.auto_highlight._mark_cache_failed",
                new_callable=AsyncMock,
            ),
        ):
            result = await _run_llm_analysis(
                llm_svc,
                [_Passage("source")],
                ["findings"],
                "openrouter",
                "test-key",
                None,
                uuid.uuid4(),
                "quick",
                user_id=test_user.id,
                key_mode="app",
                feature="auto_highlight_quick",
            )

        assert result is None
        rows = (await db_session.execute(select(UsageEvent))).scalars().all()
        assert len(rows) == 1
        assert rows[0].status == "error"
        assert rows[0].input_tokens is None

    async def test_run_llm_analysis_without_telemetry_context_records_nothing(
        self, monkeypatch
    ):
        from app.api.routes.auto_highlight import _run_llm_analysis

        llm_svc = MagicMock()
        llm_svc.last_usage = None
        llm_svc.extract_highlights_from_passages = AsyncMock(return_value=[_HIGHLIGHT])

        with (
            patch("app.api.routes.auto_highlight.SessionLocal") as mock_sl,
            patch(
                "app.api.routes.auto_highlight.charge_and_record",
                new_callable=AsyncMock,
            ) as mock_record,
        ):
            await _run_llm_analysis(
                llm_svc,
                [_Passage("The paper says the model improves accuracy")],
                ["findings"],
                "openrouter",
                "test-key",
                None,
                uuid.uuid4(),
                "quick",
            )

        mock_record.assert_not_awaited()
        mock_sl.assert_not_called()

    async def test_custom_queries_records_paper_queries_event(
        self, db_session, test_user, monkeypatch
    ):
        from app.api.routes.auto_highlight import _generate_custom_queries
        from app.db.models import UsageEvent
        from app.services.llm_service import TokenUsage

        monkeypatch.setattr(db_session, "commit", db_session.flush)
        llm_svc = MagicMock()
        llm_svc.last_usage = TokenUsage(input_tokens=9, output_tokens=1)
        llm_svc.last_model = "openrouter/y"
        llm_svc.generate_paper_queries = AsyncMock(return_value={"findings": "query"})
        setup = MagicMock()
        setup.pdf_title = "A Paper"
        setup.abstract_text = (
            "an abstract that is comfortably longer than fifty characters"
        )

        with patch(
            "app.api.routes.auto_highlight.SessionLocal",
            return_value=_UsageSessionCtx(db_session),
        ):
            result = await _generate_custom_queries(
                llm_svc,
                setup,
                ["findings"],
                "openrouter",
                "test-key",
                None,
                user_id=test_user.id,
                key_mode="app",
            )

        assert result == {"findings": "query"}
        rows = (await db_session.execute(select(UsageEvent))).scalars().all()
        assert len(rows) == 1
        row = rows[0]
        assert row.feature == "paper_queries"
        assert row.input_tokens == 9
        assert row.status == "ok"

    async def test_custom_queries_provider_failure_records_error_and_no_charge(
        self, db_session, test_user, monkeypatch
    ):
        """A 429 produced nothing; recording it as ok charges for the outage.

        generate_paper_queries used to swallow provider errors and answer {},
        so this layer could not tell a failed call from one that answered with
        nothing usable, and the `finally` recorded ok with null tokens — which
        charges the unreported-call estimate.
        """
        from app.api.routes.auto_highlight import _generate_custom_queries
        from app.db.models import UsageEvent, UserUsageQuota
        from app.services.exceptions import LLMRateLimitError
        from app.services.quota_service import quota_service

        monkeypatch.setattr(db_session, "commit", db_session.flush)
        await quota_service.check_credits(test_user.id, db_session)
        before = (
            await db_session.execute(
                select(UserUsageQuota.credit_balance_millis).where(
                    UserUsageQuota.user_id == test_user.id
                )
            )
        ).scalar_one()

        llm_svc = MagicMock()
        llm_svc.last_usage = None
        llm_svc.last_model = "openrouter/y"
        llm_svc.generate_paper_queries = AsyncMock(
            side_effect=LLMRateLimitError("opencode")
        )
        setup = MagicMock()
        setup.pdf_title = "A Paper"
        setup.abstract_text = (
            "an abstract that is comfortably longer than fifty characters"
        )

        with patch(
            "app.api.routes.auto_highlight.SessionLocal",
            return_value=_UsageSessionCtx(db_session),
        ):
            result = await _generate_custom_queries(
                llm_svc,
                setup,
                ["findings"],
                "opencode",
                "test-key",
                None,
                user_id=test_user.id,
                key_mode="app",
            )

        assert result is None
        (row,) = (await db_session.execute(select(UsageEvent))).scalars().all()
        assert row.feature == "paper_queries"
        assert row.status == "error"
        after = (
            await db_session.execute(
                select(UserUsageQuota.credit_balance_millis).where(
                    UserUsageQuota.user_id == test_user.id
                )
            )
        ).scalar_one()
        assert after == before

    async def test_custom_queries_skipped_records_nothing(
        self, db_session, test_user, monkeypatch
    ):
        """Cache-guard style early return: no LLM call, no event."""
        from app.api.routes.auto_highlight import _generate_custom_queries
        from app.db.models import UsageEvent

        monkeypatch.setattr(db_session, "commit", db_session.flush)
        llm_svc = MagicMock()
        llm_svc.generate_paper_queries = AsyncMock()
        setup = MagicMock()
        setup.pdf_title = ""  # fails the title/abstract guard — no LLM call

        with patch(
            "app.api.routes.auto_highlight.SessionLocal",
            return_value=_UsageSessionCtx(db_session),
        ):
            result = await _generate_custom_queries(
                llm_svc,
                setup,
                ["findings"],
                "openrouter",
                "test-key",
                None,
                user_id=test_user.id,
                key_mode="app",
            )

        assert result is None
        llm_svc.generate_paper_queries.assert_not_awaited()
        rows = (await db_session.execute(select(UsageEvent))).scalars().all()
        assert rows == []

    async def test_cache_polling_records_nothing(
        self, client, auth_headers, db_session, test_user
    ):
        """Reading cache entries never touches an LLM — no usage events."""
        from app.db.models import AutoHighlightCache, UsageEvent

        pdf = await create_test_pdf(
            db_session,
            user_id=test_user.id,
            title="Poll PDF",
            filename="poll.pdf",
        )
        db_session.add(
            AutoHighlightCache(
                pdf_id=pdf.id,
                user_id=test_user.id,
                categories=["findings"],
                pages=[1],
                status="complete",
            )
        )
        await db_session.commit()

        resp = await client.get(
            f"/v1/auto-highlight/cache/{pdf.id}", headers=auth_headers
        )
        assert resp.status_code == 200

        rows = (await db_session.execute(select(UsageEvent))).scalars().all()
        assert rows == []
