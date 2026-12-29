"""What the tests of the new app's modules share."""

import socket
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.api import deps
from app.db.models import (
    Citation,
    Collection,
    Pdf,
    PdfChunk,
    PdfCollection,
    PdfIndexStatus,
    User,
)
from app.main import app
from app.middleware.rate_limit import limiter
from tests.helpers import init_http_clients


@pytest_asyncio.fixture
async def browser(db_session, test_user, monkeypatch):
    async def override_get_db():
        yield db_session

    init_http_clients()
    monkeypatch.setattr(limiter, "enabled", False)
    app.dependency_overrides[deps.get_db] = override_get_db
    app.dependency_overrides[deps.get_current_user] = lambda: test_user
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://beta.test"
    ) as client:
        yield client
    app.dependency_overrides.clear()


@pytest.fixture
def paper(db_session, test_user):
    """Adds a paper to the library, with whatever a test needs it to have."""
    count = 0

    async def _paper(
        title: str = "A paper",
        *,
        user: User = test_user,
        citation: dict | None = None,
        index: str | None = "indexed",
        problem: str | None = None,
        chunks: tuple[tuple[int, str, list[float] | None], ...] = (),
        **values,
    ) -> Pdf:
        nonlocal count
        count += 1
        added = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=count)
        pdf = Pdf(
            **{
                "user_id": user.id,
                "title": title,
                "filename": f"pdfs/{uuid.uuid4()}_paper.pdf",
                "uploaded_at": added,
                "page_count": 10,
                "storage_key": "somewhere",
                **values,
            }
        )
        db_session.add(pdf)
        await db_session.flush()
        ids = {"pdf_id": pdf.id, "user_id": user.id}
        if index:
            db_session.add(PdfIndexStatus(**ids, status=index, error_message=problem))
        if citation:
            db_session.add(Citation(**ids, **{"bibtex": "@misc{x}", **citation}))
        for place, (page, content, embedding) in enumerate(chunks):
            db_session.add(
                PdfChunk(
                    **ids,
                    chunk_index=place,
                    page_number=page,
                    end_page_number=page,
                    content=content,
                    embedding=embedding,
                )
            )
        await db_session.commit()
        return pdf

    return _paper


@pytest.fixture
def collection(db_session, test_user):
    async def _collection(name: str, *papers: Pdf, user: User = test_user) -> str:
        row = Collection(user_id=user.id, name=name, position=0)
        db_session.add(row)
        await db_session.flush()
        for pdf in papers:
            db_session.add(PdfCollection(pdf_id=pdf.id, collection_id=row.id))
        await db_session.commit()
        return str(row.id)

    return _collection


@pytest.fixture
def internet(monkeypatch, respx_mock):
    """Every name leads to a public address, and respx answers for it."""
    real = socket.getaddrinfo

    def resolve(host, *args, **kwargs):
        numeric = str(host).replace(".", "").isdigit() or host == "localhost"
        return real(host if numeric else "93.184.215.14", *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    return respx_mock
