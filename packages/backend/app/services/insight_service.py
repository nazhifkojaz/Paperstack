"""Collection-level insight generation (Phase 3: synthesis + gaps)."""

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from time import perf_counter

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import SessionLocal
from app.db.models import (
    Citation,
    Collection,
    CollectionInsight,
    Pdf,
    PdfCollection,
    PdfSummary,
)
from app.modules.jobs import JobPayload, enqueue, is_active
from app.services.job_access import JobAccessDenied, resolve_job_access
from app.services.llm_service import LLMService
from app.services.quota_service import DEFAULT_TIER
from app.services.usage_service import charge_and_record

logger = logging.getLogger(__name__)

MIN_SUMMARIZED_PAPERS = 2
TOO_FEW_SUMMARIES = "Generate summaries for at least 2 papers first."

# Cap the bundle at 20 papers and ~1200 chars per paper block.
MAX_BUNDLE_PAPERS = 20
_MAX_BLOCK_CHARS = 1200

# One-shot retry for transient LLM transport errors (a single OpenRouter blip
# shouldn't cost the user a manual re-trigger + quota). Only transport errors
# are retried — parse failures (ValueError) fall straight through to _mark_failed.
_INSIGHT_LLM_ATTEMPTS = 2
_INSIGHT_RETRY_DELAY_SECONDS = 1.0


async def mark_collections_stale_for_pdf(
    db: AsyncSession, pdf_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    """Mark every insight row of the collections containing ``pdf_id`` stale.

    One user-scoped UPDATE over the insight rows of every collection the PDF
    belongs to (``collection_id IN (SELECT collection_id FROM pdf_collections
    WHERE pdf_id = ...)``). Covers all insight kinds (synthesis / gaps / graph /
    recommendations), so PDF deletion, summary (re)generation, and summary cell
    edits no longer leave derived analysis serving pre-change data.

    Does NOT commit — the caller owns the transaction so this piggybacks on the
    mutating operation's commit. When called before ``db.delete(pdf)`` the
    ``pdf_collections`` rows still exist, so the subquery still resolves.
    """
    member_collections = (
        select(PdfCollection.collection_id)
        .where(PdfCollection.pdf_id == pdf_id)
        .scalar_subquery()
    )
    await db.execute(
        update(CollectionInsight)
        .where(
            CollectionInsight.collection_id.in_(member_collections),
            CollectionInsight.user_id == user_id,
        )
        .values(is_stale=True)
    )


async def _get_insight_row(
    db: AsyncSession, collection_id: uuid.UUID, kind: str
) -> CollectionInsight | None:
    result = await db.execute(
        select(CollectionInsight).where(
            CollectionInsight.collection_id == collection_id,
            CollectionInsight.kind == kind,
        )
    )
    return result.scalar_one_or_none()


async def reserve_insight(
    db: AsyncSession,
    collection_id: uuid.UUID,
    user_id: uuid.UUID,
    kind: str,
    job: JobPayload,
) -> CollectionInsight | None:
    """Mark an insight as being written and queue its job, or return None if that
    job is waiting or running already.

    The row stays locked until the caller commits, so of two requests at once only
    one queues the job. What was written before stays until there is something new.
    """
    await db.execute(
        insert(CollectionInsight)
        .values(
            collection_id=collection_id,
            user_id=user_id,
            kind=kind,
            status="generating",
        )
        .on_conflict_do_nothing(index_elements=["collection_id", "kind"])
    )
    row = (
        await db.execute(
            select(CollectionInsight)
            .where(
                CollectionInsight.collection_id == collection_id,
                CollectionInsight.kind == kind,
            )
            .with_for_update()
        )
    ).scalar_one()
    if await is_active(db, job):
        return None
    row.status = "generating"
    row.progress_pct = 0
    row.is_stale = False
    row.error_message = None
    await enqueue(db, job)
    return row


async def _mark_failed(collection_id: uuid.UUID, kind: str, error: str) -> None:
    try:
        async with SessionLocal() as db:
            row = await _get_insight_row(db, collection_id, kind)
            if row and row.status == "generating":
                row.status = "failed"
                row.progress_pct = 100
                row.error_message = error
                await db.commit()
    except Exception:
        logger.exception(
            "Failed to mark insight failed: collection_id=%s kind=%s",
            collection_id,
            kind,
        )


def _build_papers_bundle(
    paper_refs: list[tuple[uuid.UUID, str, int | None]],
    summaries: dict[uuid.UUID, PdfSummary],
) -> str:
    """Build the numbered papers bundle string for the LLM prompt.

    paper_refs is the stable ordered list of (pdf_id, title, year).
    summaries maps pdf_id -> complete PdfSummary. Papers without a summary
    are dropped here (they were already filtered out by the caller, but we
    guard defensively).
    """
    blocks: list[str] = []
    for idx, (pdf_id, title, year) in enumerate(paper_refs, 1):
        s = summaries.get(pdf_id)
        if s is None:
            continue
        year_str = str(year) if year else ""
        title_line = f"[{idx}] {title}"
        if year_str:
            title_line += f" ({year_str})"
        key_claims = "; ".join((s.key_claims or [])[:5])
        block = (
            f"{title_line}\n"
            f"TL;DR: {s.tldr or ''}\n"
            f"Method: {s.method or ''}\n"
            f"Result: {s.result or ''}\n"
            f"Key claims: {key_claims}"
        )
        if len(block) > _MAX_BLOCK_CHARS:
            block = block[:_MAX_BLOCK_CHARS]
        blocks.append(block)
    return "\n\n".join(blocks)


def _resolve_chips(
    items: list[dict], paper_refs: list[tuple[uuid.UUID, str, int | None]]
) -> list[dict]:
    """Map 1-based paper_indexes in each item to paper chip objects.

    Preserves all keys from the parsed item except ``paper_indexes``,
    which is replaced by the resolved ``papers`` chip list. Works for
    both themes (which carry ``name``) and gap items (which carry ``title``).
    """
    resolved = []
    for item in items:
        chips = []
        for idx in item.get("paper_indexes", []):
            if 1 <= idx <= len(paper_refs):
                pdf_id, title, _ = paper_refs[idx - 1]
                chips.append({"pdf_id": str(pdf_id), "title": title})
        resolved_item = {k: v for k, v in item.items() if k != "paper_indexes"}
        resolved_item["papers"] = chips
        resolved.append(resolved_item)
    return resolved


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
    """Record one collection_insight event and charge it, on its own session."""
    if key_mode is None:
        return
    try:
        async with SessionLocal() as db:
            await charge_and_record(
                db,
                llm_svc,
                user_id=user_id,
                tier=user_tier,
                feature="collection_insight",
                provider=provider,
                model=model,
                key_mode=key_mode,
                usage=usage,
                latency_ms=latency_ms,
                status=status,
            )
            await db.commit()
    except Exception:
        logger.warning("Failed to record insight usage event", exc_info=True)


async def run_insight(
    collection_id: uuid.UUID,
    user_id: uuid.UUID,
    collection_name: str,
    kind: str,
    paper_refs: list[tuple[uuid.UUID, str, int | None]],
    total_members: int,
    provider: str,
    api_key: str,
    model: str | None,
    llm_client: httpx.AsyncClient,
    key_mode: str | None = None,
    user_tier: str = DEFAULT_TIER,
) -> None:
    """Generate one collection insight. Its row is already 'generating'."""
    try:
        # Phase 1: reload complete summaries, build the bundle.
        async with SessionLocal() as db:
            row = await _get_insight_row(db, collection_id, kind)
            if not row or row.status != "generating":
                return  # deleted or superseded; stop quietly

            # Cap the bundle at MAX_BUNDLE_PAPERS papers.
            capped_refs = paper_refs[:MAX_BUNDLE_PAPERS]
            pdf_ids = [ref[0] for ref in capped_refs]
            summary_rows = await db.execute(
                select(PdfSummary).where(
                    PdfSummary.pdf_id.in_(pdf_ids),
                    PdfSummary.user_id == user_id,
                    PdfSummary.status == "complete",
                )
            )
            summaries = {s.pdf_id: s for s in summary_rows.scalars().all()}
            # Only include papers that still have a complete summary, so
            # bundle numbering stays contiguous with chip resolution.
            effective_refs = [ref for ref in capped_refs if ref[0] in summaries]
            bundle = _build_papers_bundle(effective_refs, summaries)
            paper_count = len(effective_refs)

            row.progress_pct = 30
            row.payload = {**(row.payload or {}), "paper_count": paper_count}
            await db.commit()

        # Phase 2: LLM call (no DB session held across the network call).
        # Retried once on transport errors; parse/kind ValueErrors propagate.
        llm_svc = LLMService(http_client=llm_client)
        raw = None
        llm_started = perf_counter()
        try:
            for attempt in range(_INSIGHT_LLM_ATTEMPTS):
                try:
                    if kind == "synthesis":
                        raw = await llm_svc.generate_collection_synthesis(
                            collection_name=collection_name,
                            papers_bundle=bundle,
                            paper_count=paper_count,
                            provider=provider,
                            api_key=api_key,
                            model=model,
                        )
                    elif kind == "gaps":
                        raw = await llm_svc.generate_collection_gaps(
                            collection_name=collection_name,
                            papers_bundle=bundle,
                            paper_count=paper_count,
                            provider=provider,
                            api_key=api_key,
                            model=model,
                        )
                    else:
                        raise ValueError(f"Unknown insight kind: {kind}")
                    break
                except httpx.HTTPError:
                    if attempt + 1 >= _INSIGHT_LLM_ATTEMPTS:
                        raise
                    logger.warning(
                        "Insight LLM call failed (attempt %d/%d), retrying: "
                        "collection_id=%s kind=%s",
                        attempt + 1,
                        _INSIGHT_LLM_ATTEMPTS,
                        collection_id,
                        kind,
                    )
                    await asyncio.sleep(_INSIGHT_RETRY_DELAY_SECONDS)
        except Exception:
            # Scoped to the LLM phase: pre-LLM failures (superseded rows,
            # missing summaries) return early above and never reach here.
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

        # Phase 3: resolve chips and persist.
        async with SessionLocal() as db:
            row = await _get_insight_row(db, collection_id, kind)
            if not row or row.status != "generating":
                return

            skipped_no_summary = max(total_members - len(paper_refs), 0)
            # Papers dropped because the bundle is capped at MAX_BUNDLE_PAPERS
            # (paper_refs already excludes summary-less members, so this is a
            # distinct count from skipped_no_summary).
            skipped_over_cap = max(len(paper_refs) - MAX_BUNDLE_PAPERS, 0)
            if kind == "synthesis":
                payload = {
                    "synthesis": raw["synthesis"],
                    "themes": _resolve_chips(raw["themes"], effective_refs),
                    "paper_count": paper_count,
                    "skipped_no_summary": skipped_no_summary,
                    "skipped_over_cap": skipped_over_cap,
                }
            else:
                payload = {
                    "contradictions": _resolve_chips(
                        raw["contradictions"], effective_refs
                    ),
                    "gaps": _resolve_chips(raw["gaps"], effective_refs),
                    "lineages": _resolve_chips(raw["lineages"], effective_refs),
                    "paper_count": paper_count,
                    "skipped_no_summary": skipped_no_summary,
                    "skipped_over_cap": skipped_over_cap,
                }

            # The text calls papers [1], [2] and so on: this says which they are.
            payload["papers"] = [
                {"pdf_id": str(pdf_id), "title": title}
                for pdf_id, title, _ in effective_refs
            ]
            row.status = "complete"
            row.progress_pct = 100
            row.payload = payload
            row.error_message = None
            row.model = model
            row.generated_at = datetime.now(timezone.utc)
            await db.commit()
    except ValueError:
        logger.warning(
            "Unreadable insight: collection_id=%s kind=%s",
            collection_id,
            kind,
            exc_info=True,
        )
        await _mark_failed(
            collection_id, kind, "The model's answer couldn't be read. Try again."
        )
    except Exception:
        logger.exception(
            "Insight generation crashed: collection_id=%s kind=%s",
            collection_id,
            kind,
        )
        await _mark_failed(
            collection_id, kind, "Something went wrong while writing. Try again."
        )


async def load_summarized_papers(
    db: AsyncSession, collection_id: uuid.UUID, user_id: uuid.UUID
) -> list[tuple[uuid.UUID, str, int | None]]:
    """Papers in the collection with a finished summary: (id, title, year).

    Ordered by title, so a paper keeps its number in the prompt.
    """
    rows = await db.execute(
        select(Pdf.id, Pdf.title, Citation.year)
        .join(PdfCollection, PdfCollection.pdf_id == Pdf.id)
        .outerjoin(Citation, Citation.pdf_id == Pdf.id)
        .join(
            PdfSummary,
            (PdfSummary.pdf_id == Pdf.id) & (PdfSummary.user_id == user_id),
        )
        .where(
            PdfCollection.collection_id == collection_id,
            Pdf.user_id == user_id,
            PdfSummary.status == "complete",
        )
        .order_by(Pdf.title)
    )
    return [(pdf_id, title, year) for pdf_id, title, year in rows]


async def run_insight_job(
    collection_id: uuid.UUID,
    user_id: uuid.UUID,
    kind: str,
    llm_client: httpx.AsyncClient,
) -> None:
    """Worker job: one collection insight on the user's current pick."""
    try:
        access = await resolve_job_access(user_id, "summary")
    except JobAccessDenied as exc:
        await _mark_failed(collection_id, kind, str(exc))
        return
    async with SessionLocal() as db:
        collection = await db.get(Collection, collection_id)
        if collection is None:
            return  # deleted since it was queued
        paper_refs = await load_summarized_papers(db, collection_id, user_id)
        total_members = await db.scalar(
            select(func.count(PdfCollection.pdf_id)).where(
                PdfCollection.collection_id == collection_id
            )
        )
    if len(paper_refs) < MIN_SUMMARIZED_PAPERS:
        await _mark_failed(collection_id, kind, TOO_FEW_SUMMARIES)
        return
    await run_insight(
        collection_id=collection_id,
        user_id=user_id,
        collection_name=collection.name,
        kind=kind,
        paper_refs=paper_refs,
        total_members=total_members or 0,
        provider=access.provider,
        api_key=access.api_key,
        model=access.model,
        llm_client=llm_client,
        key_mode=access.key_mode,
        user_tier=access.user_tier,
    )
