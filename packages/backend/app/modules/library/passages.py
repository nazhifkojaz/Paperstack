"""Finding passages inside papers, by their words and by their meaning."""

import logging
import re
from uuid import UUID

import httpx
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.library.names import readable
from app.modules.library.papers import read_papers
from app.services.embedding_service import EmbeddingService
from app.services.exceptions import EmbeddingError

logger = logging.getLogger(__name__)

_PER_PAPER = 2
# Below this, a passage has nothing to do with the question.
_MIN_SIMILARITY = 0.35
# Around the words that match. Control characters never occur in real text.
_START, _STOP = "\x02", "\x03"


class TextPart(BaseModel):
    text: str
    match: bool


class Passage(BaseModel):
    paper_id: UUID
    key: str | None
    title: str
    page: int
    parts: list[TextPart]


# Each list ranks passages in its own way. Adding up 1 / (60 + place) combines them
# without having to compare their scores ("reciprocal rank fusion").
_SEARCH = """
WITH question AS (SELECT websearch_to_tsquery('english', :words) AS words),
by_words AS (
    SELECT c.id, row_number() OVER (
        ORDER BY ts_rank_cd(c.search_vector, question.words) DESC, c.id
    ) AS place
    FROM pdf_chunks c, question
    WHERE c.user_id = :user_id AND c.search_vector @@ question.words {scope}
    ORDER BY place LIMIT 40
),
by_meaning AS ({by_meaning}),
best AS (
    SELECT id, sum(1.0 / (60 + place)) AS score
    FROM (SELECT * FROM by_words UNION ALL SELECT * FROM by_meaning) AS either
    GROUP BY id
),
per_paper AS (
    SELECT c.id, c.pdf_id, c.page_number, c.content, best.score, row_number() OVER (
        PARTITION BY c.pdf_id ORDER BY best.score DESC, c.id
    ) AS place
    FROM best JOIN pdf_chunks c ON c.id = best.id
),
shown AS (
    SELECT * FROM per_paper WHERE place <= :per_paper
    ORDER BY score DESC, id LIMIT :limit
)
SELECT shown.pdf_id, shown.page_number, ts_headline(
    'english', translate(shown.content, :marks, ''), question.words, :style
)
FROM shown, question ORDER BY shown.score DESC, shown.id
"""

_BY_MEANING = """
    SELECT id, row_number() OVER (ORDER BY distance) AS place
    FROM (
        SELECT c.id, c.embedding <=> CAST(:vector AS halfvec) AS distance
        FROM pdf_chunks c WHERE c.user_id = :user_id {scope}
        ORDER BY distance LIMIT 40
    ) AS nearest
    WHERE distance <= :max_distance
"""
_NO_MEANING = "SELECT CAST(NULL AS uuid) AS id, CAST(NULL AS bigint) AS place LIMIT 0"
_IN_COLLECTION = """AND c.pdf_id IN (
    SELECT pdf_id FROM pdf_collections WHERE collection_id = :collection_id
)"""


async def find_passages(
    db: AsyncSession,
    user_id: UUID,
    words: str,
    client: httpx.AsyncClient,
    *,
    collection_id: UUID | None = None,
    limit: int = 8,
) -> list[Passage]:
    params: dict[str, object] = {
        "words": words,
        "user_id": user_id,
        "per_paper": _PER_PAPER,
        "limit": limit,
        "marks": _START + _STOP,
        "style": f"StartSel={_START}, StopSel={_STOP}, MaxFragments=1,"
        " MaxWords=36, MinWords=18",
    }
    scope = ""
    if collection_id is not None:
        scope = _IN_COLLECTION
        params["collection_id"] = collection_id

    by_meaning = _NO_MEANING
    try:
        vector = await EmbeddingService(http_client=client).embed_query(words)
    except EmbeddingError as exc:
        logger.warning("Searching by words only: %s", exc)
    else:
        by_meaning = _BY_MEANING.format(scope=scope)
        params["vector"] = f"[{','.join(map(str, vector))}]"
        params["max_distance"] = 1 - _MIN_SIMILARITY

    query = _SEARCH.format(scope=scope, by_meaning=by_meaning)
    rows = [(r[0], r[1], r[2]) for r in await db.execute(text(query), params)]
    papers = {
        paper.id: paper
        for paper in await read_papers(db, user_id, list({row[0] for row in rows}))
    }
    return [
        Passage(
            paper_id=pdf_id,
            key=papers[pdf_id].key,
            title=papers[pdf_id].title,
            page=page,
            parts=_parts(headline),
        )
        for pdf_id, page, headline in rows
        if pdf_id in papers
    ]


def _parts(headline: str) -> list[TextPart]:
    """Split "a <b> c" into its matching and other pieces."""
    shown = re.sub(r"\s+", " ", readable(headline))
    pieces = re.split(f"[{_START}{_STOP}]", shown)
    return [
        TextPart(text=piece, match=place % 2 == 1)
        for place, piece in enumerate(pieces)
        if piece
    ]
