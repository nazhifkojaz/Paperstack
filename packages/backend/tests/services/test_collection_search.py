"""Which passages a search picks, asked of a real database."""

import pytest

from app.db.models import PdfChunk, PdfCollection
from app.services.vector_search_service import vector_search_service
from tests.fixtures import create_test_collection, create_test_pdf

QUERY = [1.0] + [0.0] * 1023


def _chunk(pdf, page: int, closeness: float, text: str = "Some words.") -> PdfChunk:
    """``closeness`` is its similarity to the question, from 0 to 1."""
    vector = [closeness, (1 - closeness**2) ** 0.5] + [0.0] * 1022
    return PdfChunk(
        pdf_id=pdf.id,
        user_id=pdf.user_id,
        page_number=page,
        end_page_number=page,
        chunk_index=page,
        content=text,
        embedding=vector,
    )


@pytest.fixture
async def collection(db_session, test_user):
    """A long paper that fits the question well, and two that fit a little."""
    collection = await create_test_collection(db_session, user_id=test_user.id)
    papers = [
        await create_test_pdf(
            db_session, user_id=test_user.id, title=title, filename=f"{title}.pdf"
        )
        for title in ("Long", "Short", "Other")
    ]
    long, short, other = papers
    db_session.add_all(
        PdfCollection(pdf_id=paper.id, collection_id=collection.id) for paper in papers
    )
    db_session.add_all(_chunk(long, page, 0.99 - page / 100) for page in range(1, 9))
    db_session.add_all([_chunk(short, 1, 0.6), _chunk(other, 1, 0.5)])
    await db_session.commit()
    return collection


async def _search(db, collection, top_k: int):
    found = await vector_search_service.search_collection(
        QUERY, collection.id, collection.user_id, top_k, db, query_text="anything"
    )
    return [(result.pdf_title, result.page_number) for result in found]


async def test_one_paper_does_not_take_every_place(db_session, collection):
    assert await _search(db_session, collection, 4) == [
        ("Long", 1),
        ("Long", 2),
        ("Short", 1),
        ("Other", 1),
    ]


async def test_places_that_nobody_else_wants_are_filled(db_session, collection):
    assert await _search(db_session, collection, 8) == [
        *(("Long", page) for page in range(1, 7)),
        ("Short", 1),
        ("Other", 1),
    ]


async def test_the_single_best_passage(db_session, collection):
    assert await _search(db_session, collection, 1) == [("Long", 1)]


async def test_the_best_matching_words_come_first(db_session, test_user):
    paper = await create_test_pdf(db_session, user_id=test_user.id)
    db_session.add_all(
        _chunk(paper, page, 0, "We also tried dropout in one of the many experiments.")
        for page in range(1, 30)
    )
    db_session.add(_chunk(paper, 30, 0, "Dropout: how dropout works, and why dropout."))
    await db_session.commit()

    found = await vector_search_service.search_pdf(
        QUERY, paper.id, test_user.id, 2, db_session, query_text="dropout"
    )
    assert found[0].page_number == 30
