"""Copying papers from GitHub and Google Drive to our own storage."""

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from fastapi import HTTPException
from httpx import Response
from sqlalchemy import select

from app.core import security
from app.core.config import settings
from app.db.models import AdminAuditLog, Pdf, User, UserOAuthAccount
from app.services import pdf_files
from app.services.file_copy_service import run_copy_job
from tests.fixtures import create_test_pdf
from tests.helpers import queued_jobs

PDF = b"%PDF-1.7 a paper"
GIT_SHA = hashlib.sha1(b"blob %d\0" % len(PDF) + PDF).hexdigest()
GITHUB_FILE = (
    "https://api.github.com/repos/reader/paperstack-library/contents/pdfs/a.pdf"
)
DRIVE_FILE = "https://www.googleapis.com/drive/v3/files/drive-1"


@pytest_asyncio.fixture
async def reader(job_sessions):
    """A user with both accounts connected, one paper in each. Really committed,
    because the job opens a session of its own."""
    async with job_sessions() as db:
        user = User(github_login="reader", username=f"r{uuid.uuid4().hex[:12]}")
        db.add(user)
        await db.flush()
        for provider in ("github", "google"):
            db.add(
                UserOAuthAccount(
                    user_id=user.id,
                    provider=provider,
                    provider_user_id=uuid.uuid4().hex,
                    encrypted_access_token=security.encrypt_token("token"),
                    extra_data={"github_login": "reader"},
                    token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                )
            )
        await db.commit()
    yield user
    async with job_sessions() as db:
        await db.delete(await db.get(User, user.id))
        await db.commit()


@pytest.fixture
def add_paper(job_sessions, reader):
    async def _add(**where) -> uuid.UUID:
        async with job_sessions() as db:
            pdf = Pdf(user_id=reader.id, title="A", filename="pdfs/a.pdf", **where)
            db.add(pdf)
            await db.commit()
            return pdf.id

    return _add


@pytest.fixture
def load(job_sessions):
    async def _load(pdf_id: uuid.UUID) -> Pdf | None:
        async with job_sessions() as db:
            return await db.get(Pdf, pdf_id)

    return _load


def _stored(bucket) -> dict[str, bytes]:
    return {item.key: item.get()["Body"].read() for item in bucket.objects.all()}


@pytest.mark.parametrize("place", ["github", "google"])
async def test_a_paper_is_copied_and_its_original_left_alone(
    place, reader, add_paper, load, paper_storage, respx_mock
):
    if place == "github":
        pdf_id = await add_paper(github_sha=GIT_SHA)
        respx_mock.get(GITHUB_FILE).respond(200, content=PDF)
    else:
        pdf_id = await add_paper(drive_file_id="drive-1", copy_error="login")
        md5 = hashlib.md5(PDF).hexdigest()
        respx_mock.get(DRIVE_FILE, params={"alt": "media"}).respond(200, content=PDF)
        respx_mock.get(DRIVE_FILE, params={"fields": "md5Checksum"}).respond(
            200, json={"md5Checksum": md5}
        )

    await run_copy_job(pdf_id, reader.id)
    await run_copy_job(pdf_id, reader.id)  # a job can run twice

    pdf = await load(pdf_id)
    key = f"u/{reader.id}/{pdf_id}.pdf"
    assert _stored(paper_storage) == {key: PDF}
    assert (pdf.storage_key, pdf.file_size, pdf.copy_error) == (key, len(PDF), None)
    assert pdf.sha256 == hashlib.sha256(PDF).hexdigest()
    assert pdf.github_sha or pdf.drive_file_id
    assert {call.request.method for call in respx_mock.calls} == {"GET"}


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (Response(200, content=PDF[:-1]), "changed"),
        (Response(401), "login"),
        (Response(404), "missing"),
    ],
)
async def test_a_paper_that_cannot_be_copied_says_why(
    response, reason, reader, add_paper, load, paper_storage, respx_mock
):
    pdf_id = await add_paper(github_sha=GIT_SHA)
    respx_mock.get(GITHUB_FILE).mock(return_value=response)
    await run_copy_job(pdf_id, reader.id)
    pdf = await load(pdf_id)
    assert (pdf.storage_key, pdf.copy_error) == (None, reason)
    assert _stored(paper_storage) == {}


@pytest.mark.parametrize(
    "now_there", [b"%PDF-1.7 another one", b"x" * len(PDF), b"%PDF-" + b"x" * 5000]
)
async def test_a_file_its_owner_replaced_is_not_copied(
    now_there, reader, add_paper, load, paper_storage, respx_mock, monkeypatch
):
    monkeypatch.setattr(settings, "MAX_PDF_BYTES", 1000)
    pdf_id = await add_paper(drive_file_id="drive-1", file_size=len(PDF))
    md5 = hashlib.md5(now_there).hexdigest()  # Drive only knows the new one
    respx_mock.get(DRIVE_FILE, params={"fields": "md5Checksum"}).respond(
        200, json={"md5Checksum": md5}
    )
    respx_mock.get(DRIVE_FILE, params={"alt": "media"}).respond(200, content=now_there)
    await run_copy_job(pdf_id, reader.id)
    assert (await load(pdf_id)).copy_error == "changed"
    assert _stored(paper_storage) == {}


@pytest.mark.parametrize(
    "where", [{"github_sha": GIT_SHA}, {"drive_file_id": "drive-1"}]
)
@pytest.mark.parametrize("read", [pdf_files.read, pdf_files.download])
async def test_a_huge_file_is_not_read_to_the_end(
    where, read, job_sessions, reader, add_paper, respx_mock, monkeypatch, tmp_path
):
    monkeypatch.setattr(settings, "MAX_PDF_BYTES", 200_000)
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    pdf_id, sent = await add_paper(**where), []

    async def body():
        for _ in range(100):
            sent.append(1)
            yield b"x" * 65_536

    respx_mock.get(GITHUB_FILE).mock(return_value=Response(200, content=body()))
    respx_mock.get(DRIVE_FILE).mock(return_value=Response(200, content=body()))
    async with job_sessions() as db:
        with pytest.raises(HTTPException, match="too large"):
            await read(await db.get(Pdf, pdf_id), await db.get(User, reader.id), db)
    assert len(sent) == 4
    assert list(tmp_path.iterdir()) == []


async def test_a_disconnected_account_counts_as_login(
    job_sessions, reader, add_paper, load, paper_storage
):
    pdf_id = await add_paper(github_sha=GIT_SHA)
    async with job_sessions() as db:
        accounts = await db.scalars(
            select(UserOAuthAccount).where(UserOAuthAccount.user_id == reader.id)
        )
        for account in accounts:
            await db.delete(account)
        await db.commit()
    await run_copy_job(pdf_id, reader.id)
    assert (await load(pdf_id)).copy_error == "login"


async def test_a_passing_problem_is_tried_again(
    reader, add_paper, load, paper_storage, respx_mock
):
    pdf_id = await add_paper(github_sha=GIT_SHA)
    respx_mock.get(GITHUB_FILE).mock(
        side_effect=[Response(503), Response(200, content=PDF)]
    )
    with pytest.raises(Exception, match="503"):  # the worker retries what raises
        await run_copy_job(pdf_id, reader.id)
    assert (await load(pdf_id)).copy_error == "other"
    await run_copy_job(pdf_id, reader.id)
    assert (await load(pdf_id)).storage_key is not None


async def test_a_paper_deleted_while_it_is_copied_leaves_no_file(
    job_sessions, reader, add_paper, paper_storage, respx_mock
):
    pdf_id = await add_paper(github_sha=GIT_SHA)

    async def delete_meanwhile(_request):
        async with job_sessions() as db:
            await db.delete(await db.get(Pdf, pdf_id))
            await db.commit()
        return Response(200, content=PDF)

    respx_mock.get(GITHUB_FILE).mock(side_effect=delete_meanwhile)
    await run_copy_job(pdf_id, reader.id)
    assert _stored(paper_storage) == {}


async def test_deleting_a_paper_notices_a_copy_made_meanwhile(
    job_sessions, reader, add_paper, paper_storage, respx_mock
):
    pdf_id = await add_paper(github_sha=GIT_SHA)
    respx_mock.get(GITHUB_FILE).respond(200, content=PDF)

    async def copy_meanwhile(_request):
        await run_copy_job(pdf_id, reader.id)
        return Response(200, json={})

    respx_mock.delete(GITHUB_FILE).mock(side_effect=copy_meanwhile)
    async with job_sessions() as db:
        pdf = await db.get(Pdf, pdf_id)
        await pdf_files.delete(pdf, await db.get(User, reader.id), db)
        assert f"delete_file:u/{reader.id}/{pdf_id}.pdf" in await queued_jobs(db)
        await db.rollback()


# --- the admin's side -------------------------------------------------------


@pytest_asyncio.fixture
async def papers(db_session, test_user, test_user_2):
    """Three papers elsewhere, one already here, one that is only a link."""
    rows = (
        (test_user, {}),
        (test_user, {"copy_error": "login"}),
        (test_user_2, {"copy_error": "login"}),
        (test_user, {"storage_key": "u/x/y.pdf"}),
        (test_user, {"github_sha": None}),
    )
    for number, (user, fields) in enumerate(rows):
        pdf = await create_test_pdf(
            db_session, user_id=user.id, filename=f"{number}.pdf"
        )
        for name, value in fields.items():
            setattr(pdf, name, value)
    await db_session.commit()


async def test_an_admin_sees_counts_and_starts_and_stops(
    admin_client, db_session, papers, paper_storage
):
    status = (await admin_client.get("/v1/admin/files")).json()
    assert status == {
        "configured": True,
        "stored": 1,
        "remaining": 3,
        "active": 0,
        "problems": [{"reason": "login", "papers": 2, "users": 2}],
    }

    for _ in range(2):  # starting again must not queue anything twice
        started = await admin_client.post("/v1/admin/files/copy", json={"scope": "all"})
        assert started.json()["active"] == 3
    assert all(key.startswith("copy_file:") for key in await queued_jobs(db_session))

    stopped = await admin_client.post("/v1/admin/files/stop")
    assert (stopped.json()["active"], stopped.json()["remaining"]) == (0, 3)
    actions = (await db_session.scalars(select(AdminAuditLog.action))).all()
    assert actions == ["files.copy_start"] * 2 + ["files.copy_stop"]


async def test_an_admin_can_try_it_on_their_own_papers(
    admin_client, db_session, papers, paper_storage
):
    mine = await admin_client.post("/v1/admin/files/copy", json={"scope": "mine"})
    assert mine.json()["active"] == 0
    admin = await db_session.scalar(select(User).where(User.github_login == "admin"))
    pdf = await create_test_pdf(db_session, user_id=admin.id)
    pdf_id = pdf.id
    await db_session.commit()
    mine = await admin_client.post("/v1/admin/files/copy", json={"scope": "mine"})
    assert mine.json()["active"] == 1
    assert await queued_jobs(db_session) == [f"copy_file:{pdf_id}"]


async def test_nothing_starts_without_storage(admin_client, papers):
    response = await admin_client.post("/v1/admin/files/copy", json={"scope": "all"})
    assert response.status_code == 409
    assert (await admin_client.get("/v1/admin/files")).json()["configured"] is False


async def test_only_admins_may(client, auth_headers):
    for method, path in (("GET", ""), ("POST", "/copy"), ("POST", "/stop")):
        response = await client.request(
            method,
            f"/v1/admin/files{path}",
            json={"scope": "all"},
            headers=auth_headers,
        )
        assert response.status_code == 403
