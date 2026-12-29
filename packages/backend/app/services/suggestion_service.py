"""Works that several papers of a collection cite, but that aren't in it."""

import logging
import uuid
from collections import defaultdict
from datetime import datetime, timezone

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.engine import SessionLocal
from app.db.models import (
    Citation,
    Collection,
    CollectionInsight,
    Pdf,
    PdfCollection,
    PdfSummary,
)
from app.services import openalex_client
from app.services.openalex_client import OpenAlexWork, is_same_work

logger = logging.getLogger(__name__)

KIND = "recommendations"


async def refresh_suggestions(
    db: AsyncSession, collection_id: uuid.UUID, user_id: uuid.UUID
) -> CollectionInsight:
    """Work the suggestions out again and save them.

    Asks OpenAlex what the papers cite, for those where we don't know it yet, and
    then who wrote what they cite most. Holds no transaction while it waits for
    the second answer.
    """
    rows = (
        await db.execute(
            select(
                Pdf.id,
                func.coalesce(Citation.doi, Pdf.doi),
                PdfSummary,
                Pdf.title,
                Citation.year,
            )
            .join(PdfCollection, PdfCollection.pdf_id == Pdf.id)
            .outerjoin(
                Citation, (Citation.pdf_id == Pdf.id) & (Citation.user_id == user_id)
            )
            .outerjoin(
                PdfSummary,
                (PdfSummary.pdf_id == Pdf.id) & (PdfSummary.user_id == user_id),
            )
            .where(PdfCollection.collection_id == collection_id, Pdf.user_id == user_id)
        )
    ).all()
    members = [(pdf_id, doi, summary) for pdf_id, doi, summary, _, _ in rows]
    titles = [(title, year) for _, _, _, title, year in rows]
    summaries = {pdf_id: summary for pdf_id, _, summary in members}
    summaries.update(
        await openalex_client.backfill_openalex_refs(
            db, members, user_id, settings.RECOMMENDATIONS_MAX_BACKFILL
        )
    )
    # Read before the commit, so that nothing has to be loaded again after it.
    references = {
        pdf_id: list(summary.referenced_openalex_ids or []) if summary else []
        for pdf_id, summary in summaries.items()
    }
    member_works = {
        summary.openalex_id
        for summary in summaries.values()
        if summary
        and summary.openalex_id
        and summary.openalex_id != openalex_client._OPENALEX_NOT_FOUND
    }
    await db.commit()

    with_doi = {pdf_id: doi for pdf_id, doi, _ in members if doi}
    citing: dict[str, set[uuid.UUID]] = defaultdict(set)
    for pdf_id in with_doi:
        for work in references[pdf_id]:
            if work not in member_works:
                citing[work].add(pdf_id)
    often = [
        work
        for work, papers in citing.items()
        if len(papers) >= settings.RECOMMENDATIONS_MIN_CITING
    ]
    # Some turn out to be copies of each other or of a paper that is here.
    often.sort(key=lambda work: -len(citing[work]))
    candidates = often[: 3 * settings.RECOMMENDATIONS_MAX_RESULTS]
    member_dois = {openalex_client.normalize_doi(doi) for doi in with_doi.values()}
    works = {
        work.openalex_id: work
        for work in await openalex_client.fetch_works_batch(candidates)
    }
    found: list[tuple[OpenAlexWork, set[uuid.UUID]]] = []
    for id_ in candidates:
        work = works.get(id_)
        if work is None:
            continue
        if work.doi and openalex_client.normalize_doi(work.doi) in member_dois:
            continue
        if any(is_same_work(work, title, year) for title, year in titles):
            continue
        papers = citing[id_]
        for at, (other, by) in enumerate(found):
            if is_same_work(work, other.title, other.year):
                # The one with a DOI is easier to find a file for.
                found[at] = (other if other.doi else work, by | papers)
                break
        else:
            found.append((work, papers))
    found.sort(key=lambda item: -len(item[1]))

    # The current site relies on exactly these names.
    payload = {
        "suggestions": [
            {
                "openalex_id": work.openalex_id,
                "title": work.title,
                "authors": work.authors,
                "year": work.year,
                "doi": work.doi,
                "cited_by_count": len(papers),
            }
            for work, papers in found[: settings.RECOMMENDATIONS_MAX_RESULTS]
        ],
        "papers_total": len(members),
        "papers_with_refs": sum(bool(references[pdf_id]) for pdf_id in with_doi),
        "papers_without_doi": len(members) - len(with_doi),
    }
    values = {
        "status": "complete",
        "progress_pct": 100,
        "is_stale": False,
        "error_message": None,
        "payload": payload,
        "model": None,
        "generated_at": datetime.now(timezone.utc),
    }
    row = (
        await db.execute(
            insert(CollectionInsight)
            .values(collection_id=collection_id, user_id=user_id, kind=KIND, **values)
            .on_conflict_do_update(
                index_elements=["collection_id", "kind"], set_=values
            )
            .returning(CollectionInsight),
            execution_options={"populate_existing": True},
        )
    ).scalar_one()
    await db.commit()
    return row


async def run_suggestions(collection_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Worker job. If it fails, the suggestions from before stay."""
    async with SessionLocal() as db:
        if await db.get(Collection, collection_id) is None:
            return  # deleted since it was queued
        try:
            await refresh_suggestions(db, collection_id, user_id)
        except httpx.HTTPError:
            logger.warning("No suggestions for collection %s", collection_id)
            await db.rollback()
            failed = {"status": "failed", "error_message": "OpenAlex didn't answer."}
            await db.execute(
                insert(CollectionInsight)
                .values(
                    collection_id=collection_id, user_id=user_id, kind=KIND, **failed
                )
                .on_conflict_do_update(
                    index_elements=["collection_id", "kind"], set_=failed
                )
            )
            await db.commit()
