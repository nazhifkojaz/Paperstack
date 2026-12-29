"""What the settings of the new app show about an account."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.db.models import (
    Base,
    ChatConversation,
    Collection,
    Pdf,
    PdfCollection,
    User,
    UserOAuthAccount,
)
from app.modules.account import deletion, run_account_deletion
from tests.helpers import queued_jobs


async def test_logins_and_what_is_stored(browser, db_session, test_user, paper):
    other = User(id=uuid.uuid4(), username="someone", storage_provider="github")
    db_session.add(other)
    await db_session.flush()
    for user, provider, email in (
        (test_user, "google", "ada@example.org"),
        (other, "google", "someone@example.org"),
    ):
        db_session.add(
            UserOAuthAccount(
                user_id=user.id,
                provider=provider,
                provider_user_id=f"{user.id}-{provider}",
                email=email,
            )
        )
    await paper(storage_key="papers/1.pdf", file_size=3_000_000_000)
    await paper(storage_key="papers/2.pdf", file_size=5)
    await paper(
        storage_key=None, file_size=70
    )  # still in the user's own GitHub repo or Drive
    await paper(user=other, storage_key="papers/3.pdf", file_size=900)

    assert (await browser.get("/v2/account")).json() == {
        "logins": [
            {"provider": "github", "email": None},
            {"provider": "google", "email": "ada@example.org"},
        ],
        "files": 2,
        "bytes": 3_000_000_005,
        "bytes_limit": 1_000_000_000,
    }


async def test_an_account_without_papers(browser):
    account = (await browser.get("/v2/account")).json()
    assert (account["files"], account["bytes"]) == (0, 0)


# --- deleting an account ----------------------------------------------------


async def _delete_after(browser) -> str | None:
    return (await browser.get("/v1/auth/me")).json()["delete_after"]


async def test_deleting_an_account_waits_a_week_and_can_be_undone(
    browser, db_session, test_user
):
    url = "/v2/account/deletion"
    typo = await browser.post(url, json={"username": "someone-else"})
    assert (typo.status_code, typo.json()["detail"]) == (
        422,
        "That isn't your username.",
    )
    assert await _delete_after(browser) is None

    name = {"username": f" {test_user.username.upper()} "}
    when = (await browser.post(url, json=name)).json()["delete_after"]
    wait = datetime.fromisoformat(when) - datetime.now(timezone.utc)
    assert timedelta(days=6, hours=23) < wait < timedelta(days=7, hours=1)
    assert await _delete_after(browser) == when
    assert (await browser.post(url, json=name)).json()["delete_after"] == when
    assert await queued_jobs(db_session) == [f"delete_account:{test_user.id}"]
    starts_later = "SELECT execute_after > now() + interval '7 days' FROM pgqueuer"
    assert await db_session.scalar(text(starts_later))

    for _ in range(2):  # another tab may do the same
        assert (await browser.delete(url)).status_code == 204
    assert await _delete_after(browser) is None
    assert await queued_jobs(db_session) == []


async def test_after_the_week_it_is_too_late(browser, db_session, test_user):
    test_user.delete_after = datetime.now(timezone.utc) - timedelta(seconds=1)
    await db_session.commit()
    assert (await browser.delete("/v2/account/deletion")).status_code == 409


@pytest.fixture
async def account(job_sessions, paper_storage):
    """Makes an account that has something of everything, for real."""
    made = []

    async def _account(delete_after: datetime | None) -> uuid.UUID:
        async with job_sessions() as db:
            user = User(
                username=f"u{uuid.uuid4().hex[:8]}",
                email="someone@example.com",
                delete_after=delete_after,
            )
            db.add(user)
            await db.flush()
            made.append(user.id)
            mine = Collection(user_id=user.id, name="Mine", position=0)
            db.add(mine)
            for number in range(3):
                pdf = Pdf(
                    user_id=user.id, title=f"{number}", filename=f"{uuid.uuid4()}"
                )
                db.add(pdf)
                await db.flush()
                pdf.storage_key = f"u/{user.id}/{pdf.id}.pdf"
                paper_storage.put_object(Key=pdf.storage_key, Body=b"%PDF-")
                db.add(PdfCollection(pdf_id=pdf.id, collection_id=mine.id))
                db.add(ChatConversation(user_id=user.id, pdf_id=pdf.id, title="Why?"))
            await db.commit()
        # Left behind by an upload that broke off.
        paper_storage.put_object(Key=f"u/{user.id}/unknown.pdf", Body=b"%PDF-")
        return user.id

    yield _account
    async with job_sessions() as db:
        for user_id in made:
            if user := await db.get(User, user_id):
                await db.delete(user)
        await db.commit()


async def _rows_of(sessions, user_id: uuid.UUID) -> set[str]:
    """The tables that still know this account."""
    async with sessions() as db:
        return {
            table.name
            for table in Base.metadata.sorted_tables
            for column in table.columns
            if any(key.target_fullname == "users.id" for key in column.foreign_keys)
            and await db.scalar(table.select().where(column == user_id).limit(1))
        }


def test_every_table_with_something_of_a_user_goes_along():
    stays = {
        f"{table.name}.{column.name}"
        for table in Base.metadata.sorted_tables
        for column in table.columns
        for key in column.foreign_keys
        if key.target_fullname == "users.id" and key.ondelete != "CASCADE"
    }
    # What an admin changed stays, without a link to the account.
    assert stays == {"admin_audit_log.actor_user_id", "app_settings.updated_by"}


async def test_the_job_deletes_everything_of_one_account(
    account, job_sessions, paper_storage, monkeypatch
):
    monkeypatch.setattr(deletion, "_PAPERS_AT_ONCE", 2)
    forgotten = []

    async def forget_errors_of(_db, user_id):
        forgotten.append(user_id)

    monkeypatch.setattr(deletion, "forget_errors_of", forget_errors_of)
    now = datetime.now(timezone.utc)
    gone, stays = await account(now), await account(None)
    before = {"pdfs", "collections", "chat_conversations"}
    assert await _rows_of(job_sessions, gone) == before

    await run_account_deletion(gone)

    assert forgotten == [gone]
    assert await _rows_of(job_sessions, gone) == set()
    async with job_sessions() as db:
        assert await db.get(User, gone) is None
    files = [item.key for item in paper_storage.objects.all()]
    assert len(files) == 4 and all(key.startswith(f"u/{stays}/") for key in files)
    assert await _rows_of(job_sessions, stays) == before

    # Stopped between the database and the files: the next run does the rest.
    paper_storage.put_object(Key=f"u/{gone}/late.pdf", Body=b"%PDF-")
    await run_account_deletion(gone)
    assert len(list(paper_storage.objects.all())) == 4


@pytest.mark.parametrize("days", [None, 1])
async def test_the_job_leaves_an_account_that_should_stay(
    days, account, job_sessions, paper_storage
):
    due = days and datetime.now(timezone.utc) + timedelta(days=days)
    user_id = await account(due)
    await run_account_deletion(user_id)
    assert "pdfs" in await _rows_of(job_sessions, user_id)
    assert len(list(paper_storage.objects.all())) == 4
