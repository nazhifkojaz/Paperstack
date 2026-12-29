"""How much room accounts have for papers in our own storage."""

import asyncio
from io import BytesIO

import pytest
from sqlalchemy import select

from app.core import security
from app.core.config import settings
from app.db.models import Pdf, TierQuota
from app.modules.files import paper_files
from app.services.config_service import config_service

FULL = 1_000_000 - 100  # of the one MB below; a test paper is larger than 100 bytes


@pytest.fixture(autouse=True)
def one_mb(monkeypatch, paper_storage):
    monkeypatch.setattr(settings, "STORAGE_LIMIT_MB", 1)
    config_service.reset()
    yield
    config_service.reset()


async def _add(browser, data: bytes):
    return await browser.post("/v2/papers", files={"file": ("p.pdf", BytesIO(data))})


async def test_a_file_that_does_not_fit(
    browser, client, auth_headers, paper, paper_storage, sample_pdf_bytes, db_session
):
    old = await paper(storage_key="u/1/old.pdf", file_size=FULL)
    refused = await _add(browser, sample_pdf_bytes)
    assert refused.status_code == 413
    assert refused.json()["detail"] == (
        "There isn't enough room for this file: 1 MB of your 1 MB is in use. Delete"
        " papers that you don't need, then try again."
    )
    current_site = await client.post(
        "/v1/pdfs/upload",
        files={"file": ("p.pdf", BytesIO(sample_pdf_bytes), "application/pdf")},
        data={"title": "A paper"},
        headers=auth_headers,
    )
    assert current_site.status_code == 413
    assert list(paper_storage.objects.all()) == []

    await db_session.delete(old)
    await db_session.commit()
    assert (await _add(browser, sample_pdf_bytes)).status_code == 200


async def test_papers_that_are_elsewhere_do_not_count(browser, paper, sample_pdf_bytes):
    await paper(storage_key=None, github_sha="1", file_size=5_000_000)
    assert (await _add(browser, sample_pdf_bytes)).status_code == 200


@pytest.mark.parametrize("limit", [2, -1])
async def test_the_limit_from_the_console_counts(
    limit, browser, paper, sample_pdf_bytes, db_session
):
    await paper(storage_key="u/1/old.pdf", file_size=FULL)
    db_session.add(TierQuota(tier="free", feature="storage_mb", daily_limit=limit))
    await db_session.commit()
    await config_service.refresh(db_session)

    assert (await _add(browser, sample_pdf_bytes)).status_code == 200
    account = (await browser.get("/v2/account")).json()
    assert account["bytes_limit"] == (None if limit < 0 else 2_000_000)


async def test_paid_accounts_have_their_own_limit(
    browser, paper, sample_pdf_bytes, db_session, test_user
):
    await paper(storage_key="u/1/old.pdf", file_size=FULL)
    test_user.tier = "paid"
    await db_session.commit()
    assert (await _add(browser, sample_pdf_bytes)).status_code == 200


async def test_two_files_cannot_both_take_the_last_room(
    concurrent_clients,
    concurrent_user,
    concurrent_session_factory,
    paper_storage,
    sample_pdf_bytes,
    monkeypatch,
):
    async with concurrent_session_factory() as db:
        old = Pdf(
            user_id=concurrent_user.id,
            title="Old",
            filename="old",
            storage_key="u/1/old.pdf",
            file_size=1_000_000 - len(sample_pdf_bytes) - 10,
        )
        db.add(old)
        await db.commit()

    # Hold both back until each has been told that its file fits.
    bucket = paper_files()
    assert bucket is not None
    put, both_here = type(bucket).put, asyncio.Barrier(2)

    async def slow_put(self, key, data):
        await asyncio.wait_for(both_here.wait(), 10)
        await put(self, key, data)

    monkeypatch.setattr(type(bucket), "put", slow_put)
    token = security.create_access_token(str(concurrent_user.id))
    headers = {"Authorization": f"Bearer {token}"}

    async def add(client, extra: bytes):
        file = ("p.pdf", BytesIO(sample_pdf_bytes + extra))
        return await client.post("/v2/papers", files={"file": file}, headers=headers)

    first, second = concurrent_clients
    answers = await asyncio.gather(add(first, b"1"), add(second, b"2"))

    assert sorted(answer.status_code for answer in answers) == [200, 413]
    async with concurrent_session_factory() as db:
        keys = select(Pdf.storage_key).where(
            Pdf.user_id == concurrent_user.id, Pdf.title != "Old"
        )
        (kept,) = (await db.scalars(keys)).all()
    assert [item.key for item in paper_storage.objects.all()] == [kept]
