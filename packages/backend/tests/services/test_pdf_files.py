"""Papers in our own storage, and older ones still in GitHub or Google Drive."""

import hashlib
import uuid
from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient, Response
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import Settings, settings
from app.db.models import Pdf
from app.modules.files import FileMissingError, paper_files
from app.services import pdf_files
from app.services.exceptions import ExternalUrlError
from app.services.pdf_download_service import PdfDownloadService, PdfSource
from tests.fixtures import create_test_pdf
from tests.helpers import queued_jobs


async def _upload(client: AsyncClient, headers: dict[str, str], data: bytes, **form):
    return await client.post(
        "/v1/pdfs/upload",
        files={"file": ("paper.pdf", BytesIO(data), "application/pdf")},
        data={"title": "A paper", **form},
        headers=headers,
    )


def _keys(bucket) -> list[str]:
    return [item.key for item in bucket.objects.all()]


# --- hosted papers ----------------------------------------------------------


async def test_an_upload_goes_to_our_storage(
    client, auth_headers, test_user, db_session, paper_storage, sample_pdf_bytes
):
    # test_user has no GitHub or Drive account to store it in.
    response = await _upload(client, auth_headers, sample_pdf_bytes)

    assert response.status_code == 200
    pdf = await db_session.get(Pdf, uuid.UUID(response.json()["id"]))
    assert pdf.storage_key == f"u/{test_user.id}/{pdf.id}.pdf"
    assert pdf.sha256 == hashlib.sha256(sample_pdf_bytes).hexdigest()
    assert pdf.stored_at is not None
    assert pdf.github_sha is None and pdf.drive_file_id is None
    stored = paper_storage.Object(pdf.storage_key).get()
    assert stored["Body"].read() == sample_pdf_bytes
    assert stored["ContentType"] == "application/pdf"
    assert await queued_jobs(db_session) == [f"index_pdf:{pdf.id}"]


async def test_its_content_comes_from_our_storage(
    client, auth_headers, paper_storage, sample_pdf_bytes
):
    uploaded = (await _upload(client, auth_headers, sample_pdf_bytes)).json()
    url = f"/v1/pdfs/{uploaded['id']}/content"

    response = await client.get(url, headers=auth_headers)
    assert response.content == sample_pdf_bytes
    assert response.headers["content-length"] == str(len(sample_pdf_bytes))

    etag = response.headers["etag"]
    again = await client.get(url, headers={**auth_headers, "If-None-Match": etag})
    assert again.status_code == 304


async def test_someone_else_cannot_read_it(
    client, auth_headers, auth_headers_2, paper_storage, sample_pdf_bytes
):
    uploaded = (await _upload(client, auth_headers, sample_pdf_bytes)).json()
    url = f"/v1/pdfs/{uploaded['id']}/content"
    assert (await client.get(url, headers=auth_headers_2)).status_code == 404


async def test_indexing_downloads_it_to_a_file(
    test_user, db_session, paper_storage, sample_pdf_bytes
):
    pdf = Pdf(id=uuid.uuid4(), user_id=test_user.id, title="A", filename="a.pdf")
    await pdf_files.store(pdf, sample_pdf_bytes, test_user, db_session)
    path = await pdf_files.download(pdf, test_user, db_session)
    try:
        assert path.read_bytes() == sample_pdf_bytes
    finally:
        path.unlink()


async def test_deleting_a_paper_queues_the_deletion_of_its_file(
    client, auth_headers, db_session, paper_storage, sample_pdf_bytes
):
    uploaded = (await _upload(client, auth_headers, sample_pdf_bytes)).json()
    (key,) = _keys(paper_storage)

    response = await client.delete(f"/v1/pdfs/{uploaded['id']}", headers=auth_headers)

    assert response.status_code == 200
    assert f"delete_file:{key}" in await queued_jobs(db_session)
    await pdf_files.run_delete_file(key)
    assert _keys(paper_storage) == []
    await pdf_files.run_delete_file(key)  # a job can run twice


async def test_a_paper_that_cannot_be_saved_leaves_no_file(
    client, auth_headers, paper_storage, sample_pdf_bytes, monkeypatch
):
    monkeypatch.setattr(
        "app.api.routes.pdfs.enqueue", AsyncMock(side_effect=RuntimeError("no queue"))
    )
    with pytest.raises(RuntimeError, match="no queue"):
        await _upload(client, auth_headers, sample_pdf_bytes)
    assert _keys(paper_storage) == []


async def test_a_missing_file_is_a_clear_error(
    client, auth_headers, paper_storage, sample_pdf_bytes
):
    uploaded = (await _upload(client, auth_headers, sample_pdf_bytes)).json()
    paper_storage.objects.all().delete()

    response = await client.get(
        f"/v1/pdfs/{uploaded['id']}/content", headers=auth_headers
    )
    assert response.status_code == 502
    assert response.json()["detail"] == "This paper's file is missing."

    bucket = paper_files()
    assert bucket is not None
    with pytest.raises(FileMissingError):
        await bucket.read("u/nobody/nothing.pdf")


# --- what may be uploaded ---------------------------------------------------


async def test_a_file_that_only_looks_like_a_pdf_is_refused(
    client, auth_headers, paper_storage
):
    response = await _upload(client, auth_headers, b"<html>not a pdf</html>")
    assert response.status_code == 400
    assert _keys(paper_storage) == []


async def test_a_file_over_the_limit_is_refused(
    client, auth_headers, paper_storage, sample_pdf_bytes, monkeypatch
):
    monkeypatch.setattr(settings, "MAX_PDF_BYTES", len(sample_pdf_bytes) - 1)
    response = await _upload(client, auth_headers, sample_pdf_bytes)
    assert response.status_code == 413
    assert _keys(paper_storage) == []


async def test_a_bad_collection_id_is_refused_before_storing(
    client, auth_headers, paper_storage, sample_pdf_bytes
):
    response = await _upload(client, auth_headers, sample_pdf_bytes, project_ids="nope")
    assert response.status_code == 422
    assert _keys(paper_storage) == []


# --- papers from before -----------------------------------------------------


@pytest.fixture
def old_backend(monkeypatch) -> AsyncMock:
    """Stands in for GitHub and Drive. ``.asked_for`` lists the providers used."""
    backend = AsyncMock()
    backend.asked_for = []

    async def get_backend(user, db, provider=None):
        backend.asked_for.append(provider)
        return backend

    monkeypatch.setattr(pdf_files, "get_storage_backend", get_backend)
    return backend


async def test_an_older_paper_is_read_from_where_it_is(
    test_user, db_session, old_backend, paper_storage
):
    test_user.storage_provider = "github"  # switched after adding the second paper
    old_backend.download_bytes.return_value = b"%PDF-old"
    on_github = Pdf(filename="pdfs/a.pdf", github_sha="abc")
    on_drive = Pdf(filename="pdfs/b.pdf", drive_file_id="drive-1")

    assert await pdf_files.read(on_github, test_user, db_session) == b"%PDF-old"
    assert await pdf_files.read(on_drive, test_user, db_session) == b"%PDF-old"

    assert old_backend.asked_for == ["github", "google"]
    old_backend.download_bytes.assert_awaited_with("drive-1", "pdfs/b.pdf")


async def test_a_copied_paper_can_be_deleted_when_the_old_login_expired(
    client, auth_headers, test_user, db_session, old_backend, paper_storage
):
    old_backend.delete.side_effect = RuntimeError("login expired")
    pdf = await create_test_pdf(db_session, user_id=test_user.id)
    pdf_id, pdf.storage_key = pdf.id, f"u/{test_user.id}/{pdf.id}.pdf"
    await db_session.commit()

    response = await client.delete(f"/v1/pdfs/{pdf_id}", headers=auth_headers)

    assert response.status_code == 200
    old_backend.delete.assert_awaited_once()
    assert (await db_session.scalars(select(Pdf.id))).all() == []


async def test_an_older_paper_stays_if_its_file_cannot_be_deleted(
    client, auth_headers, test_user, db_session, old_backend
):
    old_backend.delete.side_effect = RuntimeError("login expired")
    pdf = await create_test_pdf(db_session, user_id=test_user.id)
    await db_session.commit()
    with pytest.raises(RuntimeError, match="login expired"):
        await client.delete(f"/v1/pdfs/{pdf.id}", headers=auth_headers)
    assert await db_session.get(Pdf, pdf.id) is not None


# --- settings ---------------------------------------------------------------


def test_half_filled_in_settings_are_refused():
    with pytest.raises(ValidationError, match="all four FILES_"):
        Settings(FILES_BUCKET="papers")


async def test_the_app_can_tell_where_new_papers_go(client, auth_headers):
    me = (await client.get("/v1/auth/me", headers=auth_headers)).json()
    assert me["files_hosted"] is False


async def test_the_app_can_tell_that_papers_are_hosted(
    client, auth_headers, paper_storage
):
    me = (await client.get("/v1/auth/me", headers=auth_headers)).json()
    assert me["files_hosted"] is True


# --- checking an address before linking it ----------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/x.pdf",
        "http://169.254.169.254/latest",
        "http://10.0.0.5/",
    ],
)
async def test_internal_addresses_are_not_fetched(
    client, auth_headers, url, respx_mock
):
    route = respx_mock.route().respond(200, content=b"%PDF-1.4 secret")
    response = await client.post(
        "/v1/pdfs/check-url", json={"url": url}, headers=auth_headers
    )
    assert response.json()["valid"] is False
    assert "can't be used" in response.json()["error"]
    assert not route.called


async def test_a_large_file_is_not_read_to_the_end(
    client, auth_headers, respx_mock, monkeypatch
):
    monkeypatch.setattr(settings, "MAX_PDF_BYTES", 1000)
    url, sent = "https://93.184.216.34/big.pdf", []

    async def body():
        for _ in range(100):
            sent.append(500)
            yield b"x" * 500

    respx_mock.head(url).respond(200, headers={"content-type": "application/pdf"})
    respx_mock.get(url).mock(return_value=Response(200, content=body()))

    response = await client.post(
        "/v1/pdfs/check-url", json={"url": url}, headers=auth_headers
    )
    assert response.json()["valid"] is False
    assert "can be up to" in response.json()["error"]
    assert sum(sent) == 1500

    respx_mock.get(url).mock(return_value=Response(200, content=body()))
    with pytest.raises(ExternalUrlError, match="too large"):
        await PdfDownloadService().download_to_tempfile(
            PdfSource.EXTERNAL_URL, external_url=url
        )
