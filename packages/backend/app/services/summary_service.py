"""Per-paper structured summary generation (B1)."""

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from time import perf_counter

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.engine import SessionLocal
from app.db.models import Pdf, PdfChunk, PdfSummary, User
from app.services.exceptions import IndexingError, QuotaExhaustedError
from app.services.indexing_service import IndexingService
from app.services.insight_service import mark_collections_stale_for_pdf
from app.services.llm_service import LLMService, SUMMARY_FIELDS
from app.services.pdf_download_service import pdf_download_service
from app.services.pdf_text_utils import extract_summary_source_text
from app.services.quota_service import DEFAULT_TIER, quota_service
from app.services.usage_service import charge_and_record

logger = logging.getLogger(__name__)

# Fields the LLM writes; used to respect edited_fields on regeneration.
_GENERATED_FIELDS = SUMMARY_FIELDS + ("key_claims",)

# Recovery window for a summary stuck in 'generating'. Jobs are process-local
# asyncio tasks, so a restart mid-generation would otherwise brick the row
# forever (permanent 409). Mirrors _INSIGHT_STALE_THRESHOLD.
SUMMARY_STALE_THRESHOLD = timedelta(minutes=10)


def is_summary_stale_generating(row: PdfSummary) -> bool:
    """True when a ``generating`` row is stuck and safe to re-trigger.

    A row is considered stuck when it has been ``generating`` with an
    ``updated_at`` older than :data:`SUMMARY_STALE_THRESHOLD` — far above normal
    single-paper generation time, so a genuinely-running job is never disturbed
    (and the run-side ``status != "generating"`` guards handle supersession).
    """
    if row.status != "generating":
        return False
    if row.updated_at is None:
        return False  # freshly reserved; treat as running
    return row.updated_at < datetime.now(timezone.utc) - SUMMARY_STALE_THRESHOLD


async def compute_paper_embedding(
    pdf_id: uuid.UUID,
    user_id: uuid.UUID,
    db: AsyncSession,
) -> list[float] | None:
    """Mean of the PDF's chunk embeddings, in pure Python.

    Returns None when no embedded chunks exist. Never uses AVG(halfvec)
    (unverified in pgvector) and never loads more than one paper's chunks.
    """
    result = await db.execute(
        select(PdfChunk.embedding).where(
            PdfChunk.pdf_id == pdf_id,
            PdfChunk.user_id == user_id,
            PdfChunk.embedding.is_not(None),
        )
    )
    rows = result.scalars().all()
    if not rows:
        return None

    def _to_floats(emb) -> list[float]:
        # pgvector returns a HalfVector object (with .to_list); lists/numpy
        # are also tolerated for robustness.
        if hasattr(emb, "to_list"):
            return [float(v) for v in emb.to_list()]
        return [float(v) for v in emb]

    vectors = [_to_floats(emb) for emb in rows]
    dim = len(vectors[0])
    acc = [0.0] * dim
    for vec in vectors:
        for i, v in enumerate(vec):
            acc[i] += v
    n = len(vectors)
    return [v / n for v in acc]


async def _get_summary_row(
    db: AsyncSession, pdf_id: uuid.UUID, user_id: uuid.UUID
) -> PdfSummary | None:
    result = await db.execute(
        select(PdfSummary).where(
            PdfSummary.pdf_id == pdf_id, PdfSummary.user_id == user_id
        )
    )
    return result.scalar_one_or_none()


async def _mark_failed(pdf_id: uuid.UUID, user_id: uuid.UUID, error: str) -> None:
    try:
        async with SessionLocal() as db:
            row = await _get_summary_row(db, pdf_id, user_id)
            if row and row.status == "generating":
                row.status = "failed"
                row.progress_pct = 100
                row.error_message = error
                await db.commit()
    except Exception:
        logger.exception("Failed to mark summary failed: pdf_id=%s", pdf_id)


async def _record_usage(
    llm_svc: LLMService,
    *,
    user_id: uuid.UUID,
    key_mode: str | None,
    user_tier: str,
    provider: str,
    model: str | None,
    usage,
    latency_ms: int,
    status: str = "ok",
) -> None:
    """Record one summary usage event and charge it (fail-open).

    Background generation holds no request session, so the event and its credit
    deduction get a short-lived one that this function commits.
    """
    if key_mode is None:
        return
    try:
        async with SessionLocal() as db:
            await charge_and_record(
                db,
                llm_svc,
                user_id=user_id,
                tier=user_tier,
                feature="summary",
                provider=provider,
                model=model,
                key_mode=key_mode,
                usage=usage,
                latency_ms=latency_ms,
                status=status,
            )
            await db.commit()
    except Exception:
        logger.warning("Failed to record summary usage event", exc_info=True)


async def run_generation(
    pdf_id: uuid.UUID,
    user_id: uuid.UUID,
    provider: str,
    api_key: str,
    model: str | None,
    llm_client: httpx.AsyncClient,
    key_mode: str | None = None,
    user_tier: str = DEFAULT_TIER,
) -> None:
    """Background task for one paper. The route has already set
    status='generating' and committed."""
    try:
        # Phase 1: ensure indexed, gather source text, store the paper
        # embedding (cheap, no LLM — lands even if the LLM later fails).
        async with SessionLocal() as db:
            user = (
                await db.execute(select(User).where(User.id == user_id))
            ).scalar_one_or_none()
            pdf = (
                await db.execute(
                    select(Pdf).where(Pdf.id == pdf_id, Pdf.user_id == user_id)
                )
            ).scalar_one_or_none()
            if not user or not pdf:
                raise IndexingError("PDF not found.")

            idx_service = IndexingService(download_service=pdf_download_service)
            idx_status = await idx_service.get_or_create_status(
                str(pdf_id), str(user_id), db
            )
            await db.commit()
            await idx_service.ensure_indexed(pdf, user, idx_status, db)
            await db.commit()

            title = pdf.title
            source_text = await extract_summary_source_text(pdf_id, user_id, db)
            if len(source_text) < 50:
                raise IndexingError("Not enough indexed text to summarize this paper.")

            row = await _get_summary_row(db, pdf_id, user_id)
            if not row or row.status != "generating":
                return  # deleted or superseded; stop quietly
            if row.paper_embedding is None:
                row.paper_embedding = await compute_paper_embedding(pdf_id, user_id, db)
            row.progress_pct = 30
            await db.commit()

        # Phase 2: LLM call (no DB session held across the network call).
        llm_svc = LLMService(http_client=llm_client)
        llm_started = perf_counter()
        try:
            summary = await llm_svc.generate_paper_summary(
                title=title,
                source_text=source_text,
                provider=provider,
                api_key=api_key,
                model=model,
            )
        except Exception:
            # Scoped to the LLM call itself: pre-LLM failures (indexing,
            # thin text) never reach here, so no phantom error rows.
            await _record_usage(
                llm_svc,
                user_id=user_id,
                key_mode=key_mode,
                user_tier=user_tier,
                provider=provider,
                model=model,
                usage=None,
                latency_ms=int((perf_counter() - llm_started) * 1000),
                status="error",
            )
            raise
        await _record_usage(
            llm_svc,
            user_id=user_id,
            key_mode=key_mode,
            user_tier=user_tier,
            provider=provider,
            model=model,
            usage=getattr(llm_svc, "last_usage", None),
            latency_ms=int((perf_counter() - llm_started) * 1000),
        )

        # Phase 3: persist, respecting user edits.
        async with SessionLocal() as db:
            row = await _get_summary_row(db, pdf_id, user_id)
            if not row or row.status != "generating":
                return
            edited = set(row.edited_fields or [])
            for field in _GENERATED_FIELDS:
                if field not in edited:
                    setattr(row, field, summary.get(field))
            row.status = "complete"
            row.progress_pct = 100
            row.error_message = None
            row.model = model
            row.generated_at = datetime.now(timezone.utc)
            # The summary content changed — any collection insight derived from
            # it (synthesis / gaps / graph) is now serving pre-change data.
            await mark_collections_stale_for_pdf(db, pdf_id, user_id)
            await db.commit()
    except IndexingError as exc:
        await _mark_failed(pdf_id, user_id, str(exc))
    except ValueError as exc:
        await _mark_failed(pdf_id, user_id, f"Summary parsing failed: {exc}")
    except Exception:
        logger.exception("Summary generation crashed: pdf_id=%s", pdf_id)
        await _mark_failed(pdf_id, user_id, "Unexpected summary failure")


async def run_bulk_generation(
    pdf_ids: list[uuid.UUID],
    user_id: uuid.UUID,
    provider: str,
    api_key: str,
    model: str | None,
    llm_client: httpx.AsyncClient,
    key_mode: str | None = None,
    user_tier: str = DEFAULT_TIER,
) -> None:
    """Background task for a collection: bounded-concurrency fan-out.

    The route gates once, for the run as a whole — it cannot know in advance
    what a collection of papers will cost, and pre-charging per candidate would
    just be the old per-feature counter under a new name. Instead each paper is
    gated as its turn comes up, so a run that exhausts the budget half way
    through stops there and marks the remainder failed with a quota message,
    rather than silently spending past zero.

    BYOK runs are never gated: ``key_mode`` other than ``"app"`` skips the
    check entirely, matching the deduction side.
    """
    semaphore = asyncio.Semaphore(max(1, settings.SUMMARY_BULK_CONCURRENCY))
    metered = (key_mode or "app") == "app"
    exhausted = False

    async def _has_credits() -> bool:
        """Gate one paper. Fail-open: a checking error lets the paper run."""
        nonlocal exhausted
        if not metered or exhausted:
            return not exhausted
        try:
            async with SessionLocal() as db:
                await quota_service.check_credits(user_id, db, tier=user_tier)
                await db.commit()
            return True
        except QuotaExhaustedError:
            exhausted = True
            return False
        except Exception:
            logger.warning(
                "Credit check failed during bulk summarize for user %s; "
                "allowing the paper through",
                user_id,
                exc_info=True,
            )
            return True

    async def _one(pid: uuid.UUID) -> None:
        async with semaphore:
            if not await _has_credits():
                await _mark_failed(
                    pid, user_id, "Daily credit budget exhausted — try again tomorrow."
                )
                return
            await run_generation(
                pid, user_id, provider, api_key, model, llm_client, key_mode, user_tier
            )

    await asyncio.gather(*(_one(pid) for pid in pdf_ids), return_exceptions=True)
