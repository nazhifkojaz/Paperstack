"""Jobs that failed for good: the list for admins, and what is forgotten when."""

import json
import uuid

import pytest
from sqlalchemy import select, text

from app.db.models import AdminAuditLog
from app.db.engine import engine
from app.modules.jobs import (
    DeleteFile,
    IndexPdf,
    JobPayload,
    SummarizePdf,
    enqueue,
    forget_errors_of,
    forget_old_errors,
)

pytestmark = pytest.mark.asyncio


async def _fail(db, job: JobPayload, message: str = "still broken") -> int:
    """What PgQueuer leaves behind after the last attempt."""
    await enqueue(db, job)
    job_id = await db.scalar(
        text(
            "UPDATE pgqueuer SET status = 'failed', updated = clock_timestamp()"
            " WHERE dedupe_key = :key AND status = 'queued' RETURNING id"
        ),
        {"key": job.key},
    )
    for attempt in ("first", message):
        error = {"exception_type": "OSError", "exception_message": attempt}
        await db.execute(
            text(
                "INSERT INTO pgqueuer_log"
                " (job_id, status, priority, entrypoint, traceback, aggregated)"
                " VALUES (:id, 'exception', 5, :kind, CAST(:error AS jsonb), true)"
            ),
            {
                "id": job_id,
                "kind": job.kind,
                "error": json.dumps({**error, "traceback": f"in line 3: {attempt}"}),
            },
        )
    return job_id


async def _logged(db) -> set[int]:
    return set(await db.scalars(text("SELECT job_id FROM pgqueuer_log")))


def _index(user_id: uuid.UUID | None = None) -> IndexPdf:
    return IndexPdf(user_id=user_id or uuid.uuid4(), pdf_id=uuid.uuid4())


async def test_an_admin_sees_what_failed_and_why(admin_client, db_session, test_user):
    of_someone = _index(test_user.id)
    username = test_user.username
    await _fail(db_session, of_someone)
    await _fail(db_session, SummarizePdf(user_id=uuid.uuid4(), pdf_id=uuid.uuid4()))
    await enqueue(db_session, _index())

    answer = await admin_client.get("/v1/admin/jobs")
    assert answer.status_code == 200
    status = answer.json()
    assert (status["waiting"], status["running"], status["failed"]) == (1, 0, 2)
    assert status["waiting_since"] is not None
    newest, older = status["failed_jobs"]
    assert (newest["kind"], newest["username"]) == ("summarize_pdf", None)
    assert (older["kind"], older["username"]) == ("index_pdf", username)
    assert older["error"] == "OSError: still broken"
    assert older["traceback"] == "in line 3: still broken"
    assert older["can_be_removed"] is True


async def test_jobs_for_later_are_not_waiting(admin_client, db_session):
    await enqueue(db_session, _index())
    await db_session.execute(
        text("UPDATE pgqueuer SET execute_after = now() + interval '7 days'")
    )
    status = (await admin_client.get("/v1/admin/jobs")).json()
    assert (status["waiting"], status["waiting_since"]) == (0, None)


async def test_trying_again_and_removing(admin_client, db_session):
    first = await _fail(db_session, _index())
    second = await _fail(db_session, _index())
    await db_session.commit()

    status = (await admin_client.post(f"/v1/admin/jobs/{first}/retry")).json()
    assert (status["waiting"], status["failed"]) == (1, 1)
    status = (await admin_client.delete(f"/v1/admin/jobs/{second}")).json()
    assert (status["waiting"], status["failed"]) == (1, 0)

    # Both are done with, for example by another admin.
    assert (await admin_client.post(f"/v1/admin/jobs/{first}/retry")).status_code == 404
    assert (await admin_client.delete(f"/v1/admin/jobs/{second}")).status_code == 404
    log = await db_session.execute(
        select(AdminAuditLog.action, AdminAuditLog.target_id).order_by(AdminAuditLog.id)
    )
    assert set(log.tuples()) == {
        ("job.retry", "index_pdf"),
        ("job.forget", "index_pdf"),
    }


async def test_what_a_user_wants_gone_stays_in_the_list(admin_client, db_session):
    job = DeleteFile(user_id=uuid.uuid4(), storage_key="u/1/2.pdf")
    failed = await _fail(db_session, job)
    await db_session.commit()

    (listed,) = (await admin_client.get("/v1/admin/jobs")).json()["failed_jobs"]
    assert listed["can_be_removed"] is False
    assert (await admin_client.delete(f"/v1/admin/jobs/{failed}")).status_code == 409
    status = (await admin_client.post(f"/v1/admin/jobs/{failed}/retry")).json()
    assert (status["waiting"], status["failed"]) == (1, 0)


async def test_a_job_that_is_queued_again_already_runs_once(admin_client, db_session):
    job = _index()
    failed = await _fail(db_session, job)
    await enqueue(db_session, job)  # its owner tried again themselves
    await db_session.commit()

    status = (await admin_client.post(f"/v1/admin/jobs/{failed}/retry")).json()
    assert (status["waiting"], status["failed"]) == (1, 0)


async def test_errors_go_with_the_account(db_session, test_user):
    theirs = await _fail(db_session, _index(test_user.id))
    other = await _fail(db_session, _index())
    await forget_errors_of(db_session, test_user.id)
    assert set(await db_session.scalars(text("SELECT id FROM pgqueuer"))) == {other}
    assert theirs not in await _logged(db_session)
    assert other in await _logged(db_session)


async def test_old_errors_are_forgotten_unless_the_job_is_in_the_list(db_session):
    listed = await _fail(db_session, _index())
    finished = await _fail(db_session, _index())
    recent = await _fail(db_session, _index())
    uncounted = await _fail(db_session, _index())
    await db_session.execute(
        text("DELETE FROM pgqueuer WHERE id != :listed"), {"listed": listed}
    )
    await db_session.execute(
        text(
            "UPDATE pgqueuer_log SET created = now() - interval '31 days',"
            " aggregated = job_id != :uncounted WHERE job_id != :recent"
        ),
        {"recent": recent, "uncounted": uncounted},
    )
    await forget_old_errors(db_session)
    kept = await _logged(db_session)
    assert {listed, recent, uncounted} <= kept
    assert finished not in kept


async def test_errors_of_the_database_dont_tell_the_values():
    assert engine.sync_engine.hide_parameters


async def test_only_admins_may(client, auth_headers):
    for method, path in (("GET", ""), ("POST", "/1/retry"), ("DELETE", "/1")):
        answer = await client.request(
            method, f"/v1/admin/jobs{path}", headers=auth_headers
        )
        assert answer.status_code == 403
