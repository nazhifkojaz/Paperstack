"""A collection in the new app: comparing, connecting and summing up its papers."""

import uuid
from unittest.mock import AsyncMock

import pytest
from httpx import ConnectError
from sqlalchemy import select, update

from app.core.config import settings
from app.db.models import (
    Citation,
    Collection,
    CollectionInsight,
    Pdf,
    PdfCollection,
    PdfSummary,
    User,
)
from app.modules.jobs import BuildInsight, SummarizePdf, enqueue
from app.services import openalex_client
from app.services.exceptions import QuotaExhaustedError
from app.services.openalex_client import OpenAlexWork
from app.services.quota_service import quota_service
from app.services.suggestion_service import run_suggestions
from tests.fixtures.pdf import MINIMAL_PDF
from tests.helpers import publisher, queued_jobs


@pytest.fixture
def summary(db_session):
    async def _summary(pdf: Pdf, status: str = "complete", **values) -> None:
        ids = {"pdf_id": pdf.id, "user_id": pdf.user_id}
        db_session.add(PdfSummary(**ids, status=status, **values))
        await db_session.commit()

    return _summary


@pytest.fixture
def insight(db_session, test_user):
    """Stores what a job, or the current site, has written about a collection."""

    async def _insight(collection_id: str, kind: str, payload=None, **values) -> None:
        db_session.add(
            CollectionInsight(
                **{
                    "collection_id": uuid.UUID(collection_id),
                    "user_id": test_user.id,
                    "kind": kind,
                    "status": "complete",
                    "payload": payload,
                    **values,
                }
            )
        )
        await db_session.commit()

    return _insight


async def _get(browser, collection_id: str, part: str = "") -> dict:
    response = await browser.get(f"/v2/collections/{collection_id}{part}")
    assert response.status_code == 200, response.text
    return response.json()


async def test_the_papers_of_a_collection(browser, paper, collection):
    newest = await paper("Self-RAG", citation={"year": 2023, "authors": "Akari Asai"})
    undated = await paper("A draft")
    oldest = await paper("RAG", citation={"year": 2020, "authors": "Patrick Lewis"})
    await paper("Not in it")
    mine = await collection("Retrieval", newest, undated, oldest)

    found = await _get(browser, mine)

    assert (found["id"], found["name"]) == (mine, "Retrieval")
    assert [card["key"] for card in found["papers"]] == ["lewis2020", "asai2023", None]


async def test_collections_of_others_do_not_exist(browser, collection, test_user_2):
    theirs = await collection("Theirs", user=test_user_2)
    for method, part in (
        ("GET", ""),
        ("GET", "/table"),
        ("GET", "/briefing"),
        ("POST", "/briefing"),
        ("GET", "/connections"),
        ("POST", "/connections"),
        ("POST", "/suggestions/W1"),
    ):
        response = await browser.request(method, f"/v2/collections/{theirs}{part}")
        assert response.status_code == 404, part


# --- comparing --------------------------------------------------------------


async def test_the_table(browser, paper, collection, summary, db_session, test_user):
    papers = {
        state: await paper(state)
        for state in ("empty", "typed", "writing", "lost", "ready", "failed")
    }
    await summary(
        papers["typed"], "not_generated", method="Mine", edited_fields=["method"]
    )
    await summary(papers["writing"], "generating")
    await summary(papers["lost"], "generating")
    await summary(papers["ready"], problem="Hard", result="Good", tldr="Not here")
    await summary(papers["failed"], "failed", error_message="No text in it.")
    await enqueue(
        db_session, SummarizePdf(user_id=test_user.id, pdf_id=papers["writing"].id)
    )
    mine = await collection("Mine", *papers.values())

    table = await _get(browser, mine, "/table")
    rows = {row["paper_id"]: row for row in table["rows"]}
    row = {name: rows[str(pdf.id)] for name, pdf in papers.items()}

    assert {name: r["state"] for name, r in row.items()} == {
        "empty": "empty",
        "typed": "empty",
        "writing": "writing",
        "lost": "empty",
        "ready": "ready",
        "failed": "failed",
    }
    assert (row["typed"]["method"], row["typed"]["edited"]) == ("Mine", ["method"])
    assert (row["ready"]["problem"], row["ready"]["result"]) == ("Hard", "Good")
    assert row["failed"]["error"] == "No text in it."


# --- the briefing -----------------------------------------------------------


async def test_a_briefing_needs_two_summaries(browser, paper, collection, summary):
    first, second = await paper("One"), await paper("Two")
    await summary(first)
    mine = await collection("Mine", first, second)
    assert (await _get(browser, mine, "/briefing"))["state"] == "none"

    refused = await browser.post(f"/v2/collections/{mine}/briefing")

    assert refused.status_code == 409
    assert "at least 2 papers" in refused.json()["detail"]


@pytest.fixture
async def two_papers(paper, collection, summary, monkeypatch):
    """A collection that a briefing can be written about, and credits for it."""
    monkeypatch.setattr("app.core.config.settings.OPENCODE_API_KEY", "key")
    papers = [await paper("RAG"), await paper("Self-RAG")]
    for pdf in papers:
        await summary(pdf)
    return await collection("Mine", *papers), papers


async def test_writing_a_briefing(browser, two_papers, insight, db_session):
    mine, _ = two_papers
    old = {"synthesis": "What it said before."}
    await insight(mine, "synthesis", old, status="failed", error_message="No.")

    started = await browser.post(f"/v2/collections/{mine}/briefing")

    assert started.status_code == 202
    assert (started.json()["state"], started.json()["error"]) == ("writing", None)
    # Still there to read while the new one is written.
    assert started.json()["text"] == [[{"text": old["synthesis"], "paper_id": None}]]
    jobs = [f"build_insight:{mine}:{kind}" for kind in ("synthesis", "gaps")]
    assert await queued_jobs(db_session) == jobs

    # A second click while it is being written changes nothing.
    again = await browser.post(f"/v2/collections/{mine}/briefing")
    assert again.json()["state"] == "writing"
    assert await queued_jobs(db_session) == jobs


async def test_a_briefing_costs_credits(browser, two_papers, monkeypatch, db_session):
    mine, _ = two_papers
    monkeypatch.setattr(
        quota_service, "check_credits", AsyncMock(side_effect=QuotaExhaustedError("No"))
    )
    refused = await browser.post(f"/v2/collections/{mine}/briefing")
    assert refused.status_code == 402
    assert "credits" in refused.json()["detail"]
    assert await queued_jobs(db_session) == []


async def test_reading_a_briefing(
    browser, two_papers, insight, db_session, paper, test_user
):
    mine, (rag, self_rag) = two_papers
    gone = {"pdf_id": str(uuid.uuid4()), "title": "A deleted paper"}
    chip = {"pdf_id": str(rag.id), "title": "RAG"}
    await insight(
        mine,
        "synthesis",
        {
            "synthesis": "**Both** search [1, 2].\n\n[3] doesn't, says [9] and [2022].",
            "themes": [
                {"name": "Search", "description": "In [1].", "papers": [chip, gone]}
            ],
            "papers": [chip, {"pdf_id": str(self_rag.id), "title": "S"}, gone],
            "paper_count": 3,
            "skipped_over_cap": 4,
        },
    )
    point = {"title": "When", "description": "Always, or not.", "papers": [chip]}
    # Written before papers were stored with it, so [1] could be any of them.
    old = {"title": "Languages", "description": "Only [1] looks.", "papers": []}
    await insight(
        mine,
        "gaps",
        {"contradictions": [point], "gaps": [old], "lineages": []},
        is_stale=True,
    )

    briefing = await _get(browser, mine, "/briefing")

    def words(pieces) -> list[str]:
        names = {str(rag.id): "RAG", str(self_rag.id): "Self-RAG"}
        return [names.get(piece["paper_id"]) or piece["text"] for piece in pieces]

    assert [words(paragraph) for paragraph in briefing["text"]] == [
        ["Both search ", "RAG", "Self-RAG", "."],
        ["A deleted paper", " doesn't, says [9] and [2022]."],
    ]
    (theme,) = briefing["themes"]
    assert (theme["title"], words(theme["text"])) == ("Search", ["In ", "RAG", "."])
    assert theme["papers"] == [str(rag.id)]
    assert briefing["disagreements"][0]["title"] == "When"
    assert words(briefing["gaps"][0]["text"]) == ["Only [1] looks."]
    assert (briefing["state"], briefing["is_outdated"]) == ("ready", True)
    assert (briefing["papers_used"], briefing["papers_over_limit"]) == (3, 4)

    await db_session.execute(
        update(CollectionInsight)
        .where(CollectionInsight.kind == "gaps")
        .values(status="generating")
    )
    lost = await _get(browser, mine, "/briefing")
    assert (lost["state"], lost["error"]) == (
        "failed",
        "Writing stopped halfway. Try again.",
    )
    job = BuildInsight(
        user_id=test_user.id, collection_id=uuid.UUID(mine), insight="gaps"
    )
    await enqueue(db_session, job)
    assert (await _get(browser, mine, "/briefing"))["state"] == "writing"


# --- connections ------------------------------------------------------------


def _work(number: int, **values) -> dict:
    return {
        "openalex_id": f"W{number}",
        "title": f"Work {number}",
        "authors": ["Kenton Lee", "Ming-Wei Chang", ""],
        "year": 2019,
        "doi": f"10.1145/W{number}",
        "cited_by_count": 2,
        **values,
    }


async def test_connections(browser, paper, collection, insight, summary, db_session):
    a, b = await paper("A"), await paper("B")
    left = await paper("Not in it any more")
    in_library = await paper("Work 2", citation={"doi": "10.1145/w2"})
    by_number = await paper("Work 3")
    await summary(by_number, openalex_id="W3")
    mine = await collection("Mine", a, b, by_number)
    empty = await _get(browser, mine, "/connections")
    assert (empty["state"], empty["is_outdated"]) == ("none", True)

    def edge(source: Pdf, target: Pdf, kind: str) -> dict:
        return {"source": str(source.id), "target": str(target.id), "type": kind}

    await insight(
        mine,
        "graph",
        {
            "nodes": [
                {"id": str(a.id), "has_refs": True, "title": "A"},
                {"id": str(b.id), "has_refs": False, "title": "B"},
            ],
            "edges": [
                edge(a, b, "cites"),
                edge(a, b, "semantic"),
                edge(b, a, "shared"),
                edge(a, left, "cites"),
            ],
            "total_members": 5,
        },
    )
    await insight(
        mine,
        "recommendations",
        {"suggestions": [_work(1), _work(2), _work(3, doi=None, title=None)]},
    )

    found = await _get(browser, mine, "/connections")

    assert (found["state"], found["is_outdated"]) == ("ready", False)
    assert [
        (line["source"], line["target"], line["kind"]) for line in found["lines"]
    ] == [
        (str(a.id), str(b.id), "cites"),
        (str(a.id), str(b.id), "similar"),
    ]
    assert found["papers_over_limit"] == 3
    assert found["without_references"] == [str(b.id)]
    new, known, here = found["suggestions"]
    assert new == {
        "id": "W1",
        "title": "Work 1",
        "authors": ["Lee", "Chang"],
        "year": 2019,
        "doi": "10.1145/W1",
        "cited_by": 2,
        "paper_id": None,
        "is_here": False,
    }
    assert (known["paper_id"], known["is_here"]) == (str(in_library.id), False)
    assert (here["paper_id"], here["is_here"]) == (str(by_number.id), True)
    assert here["title"] == "Untitled"


async def test_working_connections_out(browser, paper, collection, db_session):
    a, b = await paper("A"), await paper("B")
    alone, both = await collection("Alone", a), await collection("Both", a, b)

    nothing = (await browser.post(f"/v2/collections/{alone}/connections")).json()
    assert (nothing["state"], nothing["is_outdated"]) == ("none", False)
    started = await browser.post(f"/v2/collections/{both}/connections")
    assert (started.status_code, started.json()["state"]) == (202, "working")
    assert await queued_jobs(db_session) == [f"build_graph:{both}"]


@pytest.fixture
async def citing(job_sessions):
    """A collection of two papers. Both cite some works, and the first cites more."""
    async with job_sessions() as db:
        user = User(username=f"u{uuid.uuid4().hex[:8]}", email="s@example.com")
        db.add(user)
        await db.flush()
        mine = Collection(user_id=user.id, name="Mine", position=0)
        db.add(mine)
        await db.flush()
        for number in (1, 2):
            pdf = Pdf(
                user_id=user.id,
                title=f"A paper with number {number}",
                filename=f"{number}",
                doi=f"10.1145/{number}",
            )
            db.add(pdf)
            await db.flush()
            db.add(PdfCollection(pdf_id=pdf.id, collection_id=mine.id))
            db.add(
                PdfSummary(
                    pdf_id=pdf.id,
                    user_id=user.id,
                    status="not_generated",
                    openalex_id=f"W{number}",
                    referenced_openalex_ids=["W7", "W8", "W1", "W9"],
                )
            )
        await db.commit()
    yield mine.id, user.id
    async with job_sessions() as db:
        await db.delete(await db.get(User, user.id))
        await db.commit()


async def _stored(sessions, collection_id: uuid.UUID) -> CollectionInsight:
    async with sessions() as db:
        row = await db.scalar(
            select(CollectionInsight).where(
                CollectionInsight.collection_id == collection_id
            )
        )
        assert row
        return row


async def test_copies_are_not_suggested(job_sessions, citing, monkeypatch):
    title = "Exploring the Limits of Transfer Learning"
    works = [
        OpenAlexWork("W7", title=title, year=2019),
        OpenAlexWork("W8", title=f"{title}.", year=2020, doi="10.1145/w8"),
        OpenAlexWork("W9", title="A Paper with Number 1", year=2015),
    ]
    monkeypatch.setattr(
        openalex_client, "fetch_works_batch", AsyncMock(return_value=works)
    )
    await run_suggestions(*citing)
    row = await _stored(job_sessions, citing[0])
    (suggestion,) = row.payload["suggestions"]
    assert (suggestion["openalex_id"], suggestion["cited_by_count"]) == ("W8", 2)


async def test_suggestions_stay_when_openalex_is_down(
    job_sessions, citing, monkeypatch
):
    work = OpenAlexWork(openalex_id="W7", title="Seven", authors=["Ada Lovelace"])
    monkeypatch.setattr(
        openalex_client, "fetch_works_batch", AsyncMock(return_value=[work])
    )
    await run_suggestions(*citing)
    row = await _stored(job_sessions, citing[0])
    assert row.status == "complete"
    (suggestion,) = row.payload["suggestions"]
    assert (suggestion["title"], suggestion["cited_by_count"]) == ("Seven", 2)

    monkeypatch.setattr(
        openalex_client,
        "fetch_works_batch",
        AsyncMock(side_effect=ConnectError("down")),
    )
    await run_suggestions(*citing)
    failed = await _stored(job_sessions, citing[0])
    assert (failed.status, failed.payload) == ("failed", row.payload)
    await run_suggestions(uuid.uuid4(), citing[1])  # deleted in the meantime


# --- adding what is suggested -------------------------------------------------


@pytest.fixture
async def suggested(collection, insight, paper):
    """A collection with suggestions, and how to add one of them."""
    there = await paper("There")
    mine = await collection("Mine", there)

    async def _suggested(browser, *works: dict):
        await insight(mine, "recommendations", {"suggestions": list(works)})
        return await browser.post(
            f"/v2/collections/{mine}/suggestions/{works[0]['openalex_id']}"
        )

    return mine, _suggested


async def test_adding_a_suggestion_with_a_free_copy(
    browser, suggested, internet, paper_storage, db_session
):
    mine, add = suggested
    internet.get("https://api.openalex.org/works/doi:10.1145/w1").respond(
        json={"best_oa_location": {"pdf_url": "https://ok.test/b.pdf"}}
    )
    internet.get("https://ok.test/b.pdf").respond(content=MINIMAL_PDF)

    added = (await add(browser, _work(1))).json()

    card = added["paper"]
    assert (added["is_new"], card["title"], card["doi"]) == (
        True,
        "Work 1",
        "10.1145/W1",
    )
    assert (card["has_file"], card["collections"]) == (True, [mine])
    assert await queued_jobs(db_session) == [f"index_pdf:{card['id']}"]
    (suggestion,) = (await _get(browser, mine, "/connections"))["suggestions"]
    assert (suggestion["paper_id"], suggestion["is_here"]) == (card["id"], True)


async def test_a_suggestion_that_does_not_fit_is_added_as_a_link(
    browser, suggested, internet, paper_storage, monkeypatch
):
    monkeypatch.setattr(settings, "STORAGE_LIMIT_MB", 0)
    mine, add = suggested
    internet.get("https://api.openalex.org/works/doi:10.1145/w1").respond(
        json={"best_oa_location": {"pdf_url": "https://ok.test/b.pdf"}}
    )
    internet.get("https://ok.test/b.pdf").respond(content=MINIMAL_PDF)
    publisher(internet, "10.1145/W1", "Its registered title")

    card = (await add(browser, _work(1))).json()["paper"]

    assert (card["has_file"], card["collections"]) == (False, [mine])


async def test_adding_a_suggestion_that_is_not_free(
    browser, suggested, internet, db_session
):
    mine, add = suggested
    internet.get("https://api.openalex.org/works/doi:10.1145/w1").respond(json={})
    publisher(internet, "10.1145/W1", "Its registered title")

    card = (await add(browser, _work(1))).json()["paper"]

    assert (card["has_file"], card["state"]) == (False, "none")
    assert card["source_url"] == "https://doi.org/10.1145/W1"
    assert (card["title"], card["key"]) == ("Work 1", "lewis2020")
    assert card["collections"] == [mine]
    assert await queued_jobs(db_session) == []


async def test_adding_a_suggestion_without_a_doi(browser, suggested, internet):
    _, add = suggested
    internet.get("https://api.openalex.org/works/W1").respond(
        json={"best_oa_location": {"pdf_url": "https://gone.test/a.pdf"}}
    )
    internet.get("https://gone.test/a.pdf").respond(404)

    added = await add(browser, _work(1, doi=None))

    card = added.json()["paper"]
    assert card["source_url"] == "https://openalex.org/W1"
    assert (card["authors"], card["year"]) == (["Lee", "Chang"], 2019)


async def test_adding_a_suggestion_that_is_in_the_library(
    browser, suggested, paper, db_session
):
    mine, add = suggested
    owned = await paper("Work 1", citation={"doi": "10.1145/w1"})

    added = (await add(browser, _work(1))).json()

    assert (added["is_new"], added["paper"]["id"]) == (False, str(owned.id))
    assert added["paper"]["collections"] == [mine]
    count = await db_session.scalars(select(Citation.id))
    assert len(count.all()) == 1


async def test_another_copy_in_the_library_is_used(browser, suggested, paper):
    mine, add = suggested
    owned = await paper("WORK 1", citation={"doi": "10.48550/arxiv.1"})
    added = (await add(browser, _work(1))).json()
    assert (added["is_new"], added["paper"]["id"]) == (False, str(owned.id))
    (suggestion,) = (await _get(browser, mine, "/connections"))["suggestions"]
    assert (suggestion["paper_id"], suggestion["is_here"]) == (str(owned.id), True)


async def test_only_what_was_suggested_can_be_added(browser, suggested):
    mine, add = suggested
    await add(browser, _work(1, openalex_id="W2"))
    for work_id, status in (("W1", 404), ("https:%2F%2Fevil.test", 404), ("x", 422)):
        url = f"/v2/collections/{mine}/suggestions/{work_id}"
        assert (await browser.post(url)).status_code == status
