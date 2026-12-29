"""Minimal OpenAlex client for the related-work recommender (C2).

Requests are serialized and include the polite-pool ``mailto`` parameter to
reduce rate-limit pressure. Reference lists are batch-fetched and cached on
``PdfSummary`` by the caller.
"""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import httpx

from app.core.config import settings
from app.db.models import PdfSummary

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_BASE_URL = "https://api.openalex.org"
_SEMAPHORE = asyncio.Semaphore(1)
_MAX_BATCH_SIZE = 50
_MAX_COPIES_LOOKUP = 300

# Sentinel stored in PdfSummary.openalex_id when a DOI was checked against
# OpenAlex but produced no match (distinguishes "checked, absent" from "never
# looked up" so backfill is not retried every request).
_OPENALEX_NOT_FOUND = "!"


@dataclass
class OpenAlexWork:
    openalex_id: str  # short form, e.g. "W2741809807"
    title: str | None = None
    authors: list[str] = field(default_factory=list)  # display names, first 5
    year: int | None = None
    doi: str | None = None  # bare DOI, e.g. "10.1234/abc" (strip URL prefix)
    referenced_works: list[str] = field(default_factory=list)  # short ids


def _short_id(url_or_id: str) -> str:
    """'https://openalex.org/W123' -> 'W123' (already-short ids pass through)."""
    return url_or_id.rsplit("/", 1)[-1]


def normalize_doi(doi: str) -> str:
    """Return a lowercase bare DOI suitable for OpenAlex filters/cache keys."""
    normalized = doi.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if normalized.lower().startswith(prefix):
            normalized = normalized[len(prefix) :]
            break
    return normalized.lower()


def _parse_work(data: dict) -> OpenAlexWork:
    doi = data.get("doi")
    if doi and doi.startswith("https://doi.org/"):
        doi = doi[len("https://doi.org/") :]
    return OpenAlexWork(
        openalex_id=_short_id(data["id"]),
        title=data.get("display_name"),
        authors=[
            a["author"]["display_name"]
            for a in (data.get("authorships") or [])[:5]
            if a.get("author", {}).get("display_name")
        ],
        year=data.get("publication_year"),
        doi=doi,
        referenced_works=[_short_id(w) for w in data.get("referenced_works") or []],
    )


async def fetch_works_by_dois(dois: list[str]) -> dict[str, OpenAlexWork]:
    """Resolve up to 50 DOIs in one request, keyed by normalized bare DOI."""
    normalized_dois: list[str] = []
    for doi in dois:
        normalized = normalize_doi(doi)
        if normalized and normalized not in normalized_dois:
            normalized_dois.append(normalized)
        if len(normalized_dois) == _MAX_BATCH_SIZE:
            break
    if not normalized_dois:
        return {}

    params = {
        "mailto": settings.OPENALEX_MAILTO,
        "filter": f"doi:{'|'.join(normalized_dois)}",
        "per-page": _MAX_BATCH_SIZE,
        "select": "id,display_name,authorships,publication_year,doi,referenced_works",
    }
    async with _SEMAPHORE:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(f"{_BASE_URL}/works", params=params)
    resp.raise_for_status()

    works = [_parse_work(work) for work in resp.json().get("results", [])]
    return {normalize_doi(work.doi): work for work in works if work.doi}


async def find_open_pdfs(work: str) -> list[str]:
    """Addresses where a paper can be read for free, the best one first. The paper is
    given by its DOI, or by its number at OpenAlex, such as W2741809807."""
    name = work if re.fullmatch(r"W\d+", work) else f"doi:{normalize_doi(work)}"
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(
                f"{_BASE_URL}/works/{name}",
                params={
                    "mailto": settings.OPENALEX_MAILTO,
                    "select": "best_oa_location,locations",
                },
            )
            response.raise_for_status()
            found = response.json()
    except (httpx.HTTPError, ValueError):
        return []
    places = [found.get("best_oa_location"), *(found.get("locations") or [])]
    urls = [place["pdf_url"] for place in places if place and place.get("pdf_url")]
    return list(dict.fromkeys(urls))[:4]


async def fetch_works_batch(openalex_ids: list[str]) -> list[OpenAlexWork]:
    """Resolve up to 50 OpenAlex ids to display metadata in one request."""
    if not openalex_ids:
        return []
    ids = "|".join(openalex_ids[:_MAX_BATCH_SIZE])
    params = {
        "mailto": settings.OPENALEX_MAILTO,
        "filter": f"ids.openalex:{ids}",
        "per-page": _MAX_BATCH_SIZE,
        # referenced_works excluded: batch results are for display only.
        "select": "id,display_name,authorships,publication_year,doi",
    }
    async with _SEMAPHORE:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(f"{_BASE_URL}/works", params=params)
    resp.raise_for_status()
    return [_parse_work(w) for w in resp.json().get("results", [])]


# --- Copies of the same work ---------------------------------------------
#
# OpenAlex often has a work more than once, for example as a preprint and as an
# article, and what is cited can be any of them.


def title_key(title: str | None) -> str:
    """A title without what differs between copies: capitals and punctuation."""
    plain = unicodedata.normalize("NFKC", title or "").casefold()
    return " ".join(re.findall(r"\w+", plain))


def is_same_work(work: OpenAlexWork, title: str | None, year: int | None) -> bool:
    """Whether a work is a copy of the paper with this title.

    Different papers can share a short title, such as "Random Forests", so then the
    years have to be close too.
    """
    key = title_key(title)
    if not key or title_key(work.title) != key:
        return False
    if key.count(" ") >= 3:
        return True
    return bool(work.year and year and abs(work.year - year) <= 3)


async def find_copies(
    papers: dict[str, tuple[str, int | None]], references: list[list[str]]
) -> dict[str, str]:
    """Which cited works are copies of these papers, as ``{copy: paper}``.

    ``papers`` has the title and year of each one by its OpenAlex id. Looks only at
    what is cited most, so that a large collection takes a few requests as well.
    """
    cited = Counter(work for works in references for work in works)
    wanted = [work for work, _ in cited.most_common() if work not in papers]
    wanted = wanted[:_MAX_COPIES_LOOKUP] if papers else []
    copies: dict[str, str] = {}
    try:
        for start in range(0, len(wanted), _MAX_BATCH_SIZE):
            for work in await fetch_works_batch(
                wanted[start : start + _MAX_BATCH_SIZE]
            ):
                for paper, (title, year) in papers.items():
                    if is_same_work(work, title, year):
                        copies[work.openalex_id] = paper
    except httpx.HTTPError:
        logger.warning("OpenAlex lookup of copies failed; some citations are missed")
    return copies


# --- Shared reference backfill (used by the recommendations route and the
# collection-graph build) -------------------------------------------------


def select_backfill_targets(
    members: list[tuple[uuid.UUID, str | None, str | None]], cap: int
) -> list[tuple[uuid.UUID, str]]:
    """Pick members needing an OpenAlex lookup, as ``(pdf_id, normalized_doi)``.

    ``members`` is ``(pdf_id, raw_doi_or_none, existing_openalex_id_or_none)``.
    A member with no DOI, or already resolved to a *real* ``openalex_id``, is
    skipped. Rows carrying the not-found sentinel are re-included so a later
    DOI fix (citation re-extraction, manual edit) can recover the OpenAlex link
    on the next backfill — which, after recommendations caching, only runs on an
    explicit rebuild / stale-cache recompute (bounded, batched). Capped at
    ``cap`` targets.
    """
    targets: list[tuple[uuid.UUID, str]] = []
    for pdf_id, doi, openalex_id in members:
        if len(targets) >= cap:
            break
        if not doi:
            continue
        if openalex_id is not None and openalex_id != _OPENALEX_NOT_FOUND:
            continue
        targets.append((pdf_id, normalize_doi(doi)))
    return targets


async def fetch_backfill_works(dois: list[str]) -> dict[str, OpenAlexWork] | None:
    """Resolve DOIs to works, batching in ``_MAX_BATCH_SIZE`` chunks.

    Returns a ``{normalized_doi: OpenAlexWork}`` map on success (``{}`` when the
    request(s) matched nothing), or ``None`` on HTTP failure so the caller can
    leave the rows retryable rather than caching a wrong result.
    """
    works: dict[str, OpenAlexWork] = {}
    try:
        for start in range(0, len(dois), _MAX_BATCH_SIZE):
            works.update(
                await fetch_works_by_dois(dois[start : start + _MAX_BATCH_SIZE])
            )
    except httpx.HTTPError:
        logger.warning("OpenAlex DOI backfill failed; leaving rows retryable")
        return None
    return works


def apply_backfill_works(
    db: "AsyncSession",
    targets: list[tuple[uuid.UUID, str]],
    works_by_doi: dict[str, OpenAlexWork],
    user_id: uuid.UUID,
    existing: dict[uuid.UUID, PdfSummary],
) -> dict[uuid.UUID, PdfSummary]:
    """Write ``openalex_id``/``referenced_openalex_ids`` onto the target rows.

    ``existing`` maps ``pdf_id -> PdfSummary`` for the live rows already in the
    session; targets without one get a stub ``PdfSummary`` created and added to
    ``db``. Returns the ``{pdf_id: PdfSummary}`` of newly-created stubs so the
    caller can fold them into its own summaries map (existing rows are mutated
    in place). Does NOT commit — the caller owns the transaction.
    """
    created: dict[uuid.UUID, PdfSummary] = {}
    for pdf_id, norm_doi in targets:
        summary = existing.get(pdf_id)
        if summary is None:
            summary = PdfSummary(pdf_id=pdf_id, user_id=user_id, status="not_generated")
            db.add(summary)
            created[pdf_id] = summary
        work = works_by_doi.get(norm_doi)
        if work is None:
            summary.openalex_id = _OPENALEX_NOT_FOUND
        else:
            summary.openalex_id = work.openalex_id
            summary.referenced_openalex_ids = work.referenced_works
    return created


async def backfill_openalex_refs(
    db: "AsyncSession",
    members: list[tuple[uuid.UUID, str | None, PdfSummary | None]],
    user_id: uuid.UUID,
    cap: int,
) -> dict[uuid.UUID, PdfSummary]:
    """One-shot reference backfill for a set of members (recommendations path).

    ``members`` is ``(pdf_id, raw_doi_or_none, existing_PdfSummary_or_none)``.
    Selects the unresolved members (up to ``cap``), fetches their works in
    ``_MAX_BATCH_SIZE`` chunks, and writes the results. Returns the
    ``{pdf_id: PdfSummary}`` of newly-created stub rows so the caller can merge
    them into its summaries map. On HTTP failure nothing is written (rows stay
    retryable, no stubs). Holds ``db`` across the HTTP call and does NOT commit —
    the caller owns the transaction. The graph build instead composes
    ``select_backfill_targets`` / ``fetch_backfill_works`` / ``apply_backfill_works``
    so it never holds a session across the network call.
    """
    targets = select_backfill_targets(
        [
            (pdf_id, doi, summary.openalex_id if summary is not None else None)
            for pdf_id, doi, summary in members
        ],
        cap,
    )
    if not targets:
        return {}
    works = await fetch_backfill_works([doi for _, doi in targets])
    if works is None:
        return {}
    existing = {pdf_id: s for pdf_id, _, s in members if s is not None}
    return apply_backfill_works(db, targets, works, user_id, existing)
