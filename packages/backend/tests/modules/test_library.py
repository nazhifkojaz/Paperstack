"""The new app's library: finding, adding and changing papers."""

import time
import uuid
from datetime import datetime, timedelta, timezone

import pymupdf
import pytest
import pytest_asyncio
from httpx import AsyncClient, ConnectError, Response
from sqlalchemy import select

from app.core.config import settings
from app.db.models import (
    Annotation,
    AnnotationSet,
    Citation,
    Collection,
    CollectionInsight,
    Pdf,
    PdfSummary,
    User,
)
from app.modules.jobs import IndexPdf, enqueue
from app.modules.library import find_details
from app.modules.library.names import (
    cite_key,
    family_names,
    mentions,
    placeholder_title,
    plain_text,
    readable,
)
from app.modules.library.passages import _MIN_SIMILARITY
from app.services import pdf_files
from app.services.citation_extractor import find_doi
from tests.fixtures.pdf import MINIMAL_PDF
from tests.helpers import publisher, queued_jobs

RAG = "Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks"


async def _titles(browser: AsyncClient, **params) -> list[str]:
    page = (await browser.get("/v2/papers", params=params)).json()
    return [paper["title"] for paper in page["papers"]]


# --- names ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("authors", "names"),
    [
        ("Patrick Lewis, Ethan Perez", ["Lewis", "Perez"]),
        ("Lewis, P.; Perez, E.", ["Lewis", "Perez"]),
        ("Ada Lovelace and Alan Turing", ["Lovelace", "Turing"]),
        ("Unknown Author", []),
        (" , ", []),
        (None, []),
    ],
)
def test_family_names(authors, names):
    assert family_names(authors) == names


def test_other_names():
    assert cite_key(["Müller-Lyer"], 1999) == "mullerlyer1999"
    assert cite_key(["李"], None) == "李"
    assert cite_key([], 1999) is None
    stored = f"pdfs/{uuid.uuid4()}_my_paper_v2.PDF"
    assert placeholder_title(stored) == "my paper v2"
    assert placeholder_title("linked/") == "linked"
    assert plain_text("<jats:p>A &amp; <i>B</i></jats:p>") == "A & B"


def test_text_of_a_pdf_without_its_marks():
    assert readable("**Deep** _z_ from _p(y|x)_ in _snake_case_") == (
        "Deep z from p(y|x) in snake_case"
    )
    table = "|Model|**BLEU**|\n|---|:--|\n|~~A~~<br>B|41.5|\nTable 1"
    assert readable(table).split() == ["Model", "BLEU", "A", "B", "41.5", "Table", "1"]


def test_hostile_text_takes_no_time():
    started = time.perf_counter()
    assert plain_text("<" * 300_000)
    find_doi("10.1000/x" + ")" * 300_000 + "é")
    assert time.perf_counter() - started < 1


def test_mentions_copes_with_broken_up_text():
    page = "Retrieval-Aug-\nmented Gen eration for Knowledge-Intensive NLP Tasks Lewis"
    assert mentions(page, RAG)
    assert not mentions(page, "Attention Is All You Need")
    assert not mentions("", RAG)


# --- finding ----------------------------------------------------------------


async def test_a_card_has_everything_it_shows(browser, paper, collection, db_session):
    people = [{"family": f"Author{n}"} for n in range(12)]
    pdf = await paper(
        RAG,
        citation={
            "authors": "ignored",
            "year": 2020,
            "doi": "10.1/x",
            "source": "crossref",
            "csl_json": {"author": people, "abstract": "<p>The abstract.</p>"},
        },
        last_page=6,
    )
    mine = await collection("RAG", pdf)
    marks = AnnotationSet(pdf_id=pdf.id, user_id=pdf.user_id, name="A", color="#FFFF00")
    db_session.add(marks)
    await db_session.flush()
    for color, kind in (
        ("#22c55e", "highlight"),
        ("#22C55E", "highlight"),
        (None, "highlight"),
        ("#22c55e", "rect"),
    ):
        db_session.add(
            Annotation(set_id=marks.id, page_number=1, type=kind, rects=[], color=color)
        )
    await db_session.commit()

    page = (await browser.get("/v2/papers")).json()

    assert page["total"] == 1
    (card,) = page["papers"]
    assert card.pop("added_at")
    assert card == {
        "id": str(pdf.id),
        "key": "author02020",
        "title": RAG,
        "authors": ["Author0", "Author1", "Author2"],
        "author_count": 12,
        "year": 2020,
        "doi": "10.1/x",
        "about": "The abstract.",
        "summary": "none",
        "state": "ready",
        "problem": None,
        "source_url": None,
        "has_file": True,
        "pages": 10,
        "last_page": 6,
        "highlights": [
            {"color": "findings", "count": 3},
            {"color": "highlights", "count": 1},
        ],
        "collections": [mine],
    }

    db_session.add(
        PdfSummary(pdf_id=pdf.id, user_id=pdf.user_id, status="complete", tldr="Ours.")
    )
    citation = (await db_session.scalars(select(Citation))).one()
    citation.source, citation.authors = "manual", "Ada Lovelace"
    await db_session.commit()
    (card,) = (await browser.get("/v2/papers")).json()["papers"]
    assert (card["about"], card["summary"]) == ("Ours.", "ready")
    assert (card["authors"], card["key"]) == (["Lovelace"], "lovelace2020")


async def test_the_order_of_collections(browser, db_session, test_user, test_user_2):
    made = []
    for owner, name in ((test_user, "A"), (test_user, "B"), (test_user_2, "Theirs")):
        # The first site left many of them at the same position.
        made.append(Collection(user_id=owner.id, name=name, position=0))
    db_session.add_all(made)
    await db_session.commit()
    a, b, theirs = (str(collection.id) for collection in made)

    order = {"collection_ids": [b, theirs, str(uuid.uuid4()), a]}
    assert (await browser.put("/v2/library/order", json=order)).status_code == 204

    shown = (await browser.get("/v2/library")).json()["collections"]
    assert [collection["name"] for collection in shown] == ["B", "A"]
    await db_session.refresh(made[2])
    assert made[2].position == 0


async def test_a_card_says_how_far_indexing_is(browser, paper, db_session):
    scan = "PDF has no extractable text (may be image-only)."
    await paper("scan", index="failed", problem=scan)
    locked = "This PDF is locked with a password."
    await paper("locked", index="failed", problem=locked)
    await paper("broken", index="failed", problem="OpenCode returned 402")
    await paper("never", index=None)
    await paper("stuck", index="indexing")
    for title, index in (("waiting", None), ("again", "failed")):
        pdf = await paper(title, index=index)
        await enqueue(db_session, IndexPdf(user_id=pdf.user_id, pdf_id=pdf.id))
    await db_session.commit()

    cards = (await browser.get("/v2/papers")).json()["papers"]
    assert {c["title"]: (c["state"], c["problem"]) for c in cards} == {
        "scan": ("failed", "no_text"),
        "locked": ("failed", "locked"),
        "broken": ("failed", "other"),
        "never": ("none", None),
        "stuck": ("none", None),
        "waiting": ("working", None),
        "again": ("working", None),
    }


async def test_what_can_be_shown(browser, paper, collection, db_session, test_user_2):
    unread = await paper("unread")
    reading = await paper("reading", last_page=3)
    await paper("linked", last_page=3, page_count=None, source_url="https://x.test")
    await paper("finished", last_page=10, index="failed")
    theirs = await paper("theirs", user=test_user_2, last_page=3)
    marks = AnnotationSet(pdf_id=unread.id, user_id=unread.user_id, name="A")
    db_session.add(marks)
    await db_session.flush()
    db_session.add(
        Annotation(set_id=marks.id, page_number=1, type="highlight", rects=[])
    )
    inside = await collection("Inside", unread, reading)
    others = await collection("Theirs", theirs, user=test_user_2)

    async def shown(**params) -> set[str]:
        return set(await _titles(browser, **params))

    assert await shown() == {"unread", "reading", "linked", "finished"}
    assert await shown(show="unread") == {"unread"}
    assert await shown(show="reading") == {"reading", "linked"}
    assert await shown(show="highlighted") == {"unread"}
    assert await shown(show="attention") == {"finished"}
    assert await shown(show="unfiled") == {"linked", "finished"}
    assert await shown(collection_id=inside) == {"unread", "reading"}
    assert await shown(collection_id=inside, show="reading") == {"reading"}
    assert await shown(collection_id=others) == set()

    library = (await browser.get("/v2/library")).json()
    assert library == {
        "papers": 4,
        "reading": 2,
        "unfiled": 2,
        "collections": [
            {"id": inside, "name": "Inside", "parent_id": None, "papers": 2}
        ],
    }


async def test_words_look_in_titles_authors_years_and_dois(browser, paper):
    await paper(RAG, citation={"authors": "Patrick Lewis", "year": 2020})
    await paper("100% of cases", doi="10.1145/3292500")
    assert await _titles(browser, q="lewis 2020") == [RAG]
    assert await _titles(browser, q="KNOWLEDGE retrieval") == [RAG]
    assert await _titles(browser, q="lewis 2021") == []
    assert await _titles(browser, q="3292500") == ["100% of cases"]
    assert await _titles(browser, q="%") == ["100% of cases"]


async def test_order_and_pages(browser, paper):
    now = datetime.now(timezone.utc)
    await paper("b", citation={"year": 2020}, last_read_at=now)
    await paper("C")
    await paper("a", citation={"year": 1975}, last_read_at=now - timedelta(days=1))
    assert await _titles(browser) == ["a", "C", "b"]
    assert await _titles(browser, reverse=True) == ["b", "C", "a"]
    assert await _titles(browser, sort="title") == ["a", "b", "C"]
    assert await _titles(browser, sort="year") == ["b", "a", "C"]
    assert await _titles(browser, sort="year", reverse=True) == ["a", "b", "C"]
    assert await _titles(browser, sort="read") == ["b", "a", "C"]

    page = (await browser.get("/v2/papers", params={"limit": 2, "offset": 2})).json()
    assert (page["total"], [p["title"] for p in page["papers"]]) == (3, ["b"])


def _vector(similarity: float) -> list[float]:
    """At this cosine similarity to the question, which is (1, 0, 0, ...)."""
    return [similarity, (1 - similarity**2) ** 0.5] + [0.0] * 1022


async def test_passages_by_words_and_by_meaning(
    browser, paper, collection, monkeypatch, respx_mock, test_user_2
):
    close, far = _vector(_MIN_SIMILARITY + 0.2), _vector(_MIN_SIMILARITY - 0.1)
    rag = await paper(
        RAG,
        citation={"authors": "P Lewis", "year": 2020},
        chunks=(
            (4, "**RAG** models  _generate_ more\nfactual language.", close),
            (5, "Language again.", far),
            (6, "Language, a third time.", far),
        ),
    )
    await paper("Other", chunks=((2, "Machines that write.", close), (3, "Cats.", far)))
    await paper("Theirs", user=test_user_2, chunks=((1, "Their language.", close),))

    async def find(q: str, **params) -> list[tuple[str, int]]:
        found = await browser.get("/v2/passages", params={"q": q, **params})
        return [(p["title"], p["page"]) for p in found.json()]

    # Without the service that understands meaning, words still work.
    by_words = await find("language")
    assert len(by_words) == 2 and {title for title, _ in by_words} == {RAG}
    assert await find("zebra") == []

    monkeypatch.setattr(settings, "OPENCODE_API_KEY", "key")
    respx_mock.post("https://opencode.ai/inference/go/openai/v1/embeddings").respond(
        json={"data": [{"index": 0, "embedding": _vector(1.0)}]}
    )
    found = await find("language")
    assert found[0] == (RAG, 4)  # found both ways
    assert len(found) == 3  # two at most from one paper
    assert ("Other", 2) in found
    assert set(await find("zebra")) == {(RAG, 4), ("Other", 2)}

    only = await collection("Only", rag)
    assert await find("zebra", collection_id=only) == [(RAG, 4)]

    (first, *_) = (await browser.get("/v2/passages", params={"q": "language"})).json()
    assert (first["paper_id"], first["key"]) == (str(rag.id), "lewis2020")
    assert first["parts"] == [
        {"text": "models generate more factual ", "match": False},
        {"text": "language", "match": True},
        *first["parts"][2:],
    ]


# --- adding -----------------------------------------------------------------


async def _add(browser: AsyncClient, data: bytes = MINIMAL_PDF, **form) -> Response:
    file = ("my_paper.pdf", data, "application/pdf")
    return await browser.post("/v2/papers", files={"file": file}, data=form)


async def _add_address(browser: AsyncClient, address: str) -> Response:
    return await browser.post("/v2/papers/from-address", json={"address": address})


async def test_adding_a_file(browser, paper_storage, collection, db_session):
    first, second = await collection("First"), await collection("Second")
    added = (await _add(browser, collection_id=first)).json()

    card = added["paper"]
    assert added["is_new"] is True
    assert (card["title"], card["state"], card["pages"]) == (
        "my paper",
        "working",
        None,
    )
    assert card["collections"] == [first]
    assert await queued_jobs(db_session) == [f"index_pdf:{card['id']}"]
    pdf = await db_session.get(Pdf, uuid.UUID(card["id"]))
    assert paper_storage.Object(pdf.storage_key).get()["Body"].read() == MINIMAL_PDF

    again = (await _add(browser, collection_id=second)).json()
    assert (again["is_new"], again["paper"]["id"]) == (False, card["id"])
    assert again["paper"]["collections"] == [first, second]


async def test_files_that_cannot_be_added(
    browser, paper_storage, collection, monkeypatch, test_user_2
):
    page = await _add(browser, b"<html>Please log in</html>")
    assert (page.status_code, page.json()["detail"]) == (422, "This file isn't a PDF.")
    theirs = await collection("Theirs", user=test_user_2)
    assert (await _add(browser, collection_id=theirs)).status_code == 404
    monkeypatch.setattr(settings, "MAX_PDF_BYTES", 100)
    assert (await _add(browser)).status_code == 413
    assert list(paper_storage.objects.all()) == []


@pytest.mark.parametrize(
    "address",
    [
        "2005.11401",
        " arXiv:2005.11401v4 ",
        "https://arxiv.org/abs/2005.11401v2",
        "https://arxiv.org/pdf/2005.11401",
        "10.48550/arXiv.2005.11401",
    ],
)
async def test_adding_from_arxiv(address, browser, paper_storage, internet, db_session):
    internet.get("https://arxiv.org/pdf/2005.11401").respond(content=MINIMAL_PDF)
    card = (await _add_address(browser, address)).json()["paper"]
    assert (card["title"], card["doi"]) == ("2005.11401", "10.48550/arXiv.2005.11401")
    assert card["source_url"] == "https://arxiv.org/pdf/2005.11401"
    assert card["has_file"] is True


async def test_a_doi_leads_to_a_free_copy(browser, paper_storage, internet):
    internet.get("https://api.openalex.org/works/doi:10.1145/3292500").respond(
        json={
            "best_oa_location": {"pdf_url": "https://gone.test/a.pdf"},
            "locations": [
                None,
                {"pdf_url": None},
                {"pdf_url": "https://ok.test/b.pdf"},
            ],
        }
    )
    internet.get("https://gone.test/a.pdf").respond(404)
    internet.get("https://ok.test/b.pdf").respond(content=MINIMAL_PDF)
    added = await _add_address(browser, "https://doi.org/10.1145/3292500")
    card = added.json()["paper"]
    assert (card["title"], card["doi"]) == ("b", "10.1145/3292500")


async def test_a_papers_page_leads_to_its_pdf(browser, paper_storage, internet):
    page = (
        '<html><head><meta name="citation_doi" content="doi:10.5555/abc">'
        '<meta name="citation_pdf_url" content="/files/abc.pdf"></head></html>'
    )
    internet.get("https://journal.test/article/1").respond(html=page)
    internet.get("https://journal.test/files/abc.pdf").respond(content=MINIMAL_PDF)
    added = await _add_address(browser, "https://journal.test/article/1")
    assert added.json()["paper"]["doi"] == "10.5555/abc"


async def test_addresses_without_a_paper(browser, paper_storage, internet, monkeypatch):
    evil = '<meta name="citation_pdf_url" content="http://127.0.0.1:8000/secret">'
    inside = internet.get("http://127.0.0.1:8000/secret").respond(content=MINIMAL_PDF)
    internet.get("https://evil.test/").respond(html=evil)
    internet.get("https://hop.test/").respond(
        302, headers={"location": "http://127.0.0.1:8000/secret"}
    )
    internet.get("https://plain.test/").respond(html="<p>Hello</p>")
    internet.get("https://down.test/").mock(side_effect=ConnectError("down"))
    for site in ("evil", "hop", "plain", "down"):
        response = await _add_address(browser, f"https://{site}.test/")
        assert response.status_code == 422
        assert response.json()["detail"].startswith("No free PDF found there.")
    assert not inside.called

    nonsense = await _add_address(browser, "attention is all you need")
    assert nonsense.json()["detail"].startswith("That isn't a link")

    monkeypatch.setattr(settings, "MAX_PDF_BYTES", 100)
    internet.get("https://huge.test/").respond(content=MINIMAL_PDF)
    assert (await _add_address(browser, "https://huge.test/")).status_code == 413


async def test_getting_the_file_of_a_linked_paper(
    browser, paper, paper_storage, internet, db_session, test_user
):
    site = "https://papers.test"
    linked = {"storage_key": None, "page_count": None, "index": None}
    pdf = await paper(**linked, source_url=f"{site}/a.pdf")
    download = internet.get(f"{site}/a.pdf").respond(content=MINIMAL_PDF)
    url = f"/v2/papers/{pdf.id}/file"

    card = (await browser.post(url)).json()

    assert (card["has_file"], card["state"]) == (True, "working")
    await db_session.refresh(pdf)
    assert await pdf_files.read(pdf, test_user, db_session) == MINIMAL_PDF
    assert pdf.file_size == len(MINIMAL_PDF)
    assert (await browser.post(url)).json()["has_file"] is True
    assert download.call_count == 1  # it's here now

    gone = await paper(**linked, source_url=f"{site}/gone.pdf")
    internet.get(f"{site}/gone.pdf").respond(404)
    response = await browser.post(f"/v2/papers/{gone.id}/file")
    assert response.status_code == 422
    assert response.json()["detail"].startswith("No free PDF found there.")


async def test_uploading_the_file_of_a_linked_paper(
    browser, paper, paper_storage, db_session, test_user
):
    pdf = await paper(
        storage_key=None, index=None, title="Mine", source_url="https://gone.test/"
    )
    url = f"/v2/papers/{pdf.id}/file"

    async def upload(data: bytes):
        return await browser.put(url, files={"file": ("p.pdf", data)})

    assert (await upload(b"<html>Log in to download</html>")).status_code == 422
    card = (await upload(MINIMAL_PDF)).json()

    assert (card["id"], card["title"]) == (str(pdf.id), "Mine")
    assert (card["has_file"], card["state"]) == (True, "working")
    await db_session.refresh(pdf)
    assert await pdf_files.read(pdf, test_user, db_session) == MINIMAL_PDF
    # Highlights belong to the file they were made in, so it stays.
    assert (await upload(MINIMAL_PDF)).status_code == 409


# --- finding out what a paper is --------------------------------------------


def _pdf_saying(*lines: str) -> bytes:
    with pymupdf.open() as doc:
        page = doc.new_page()
        for place, line in enumerate(lines):
            page.insert_text(
                (50, 80 + 40 * place), line, fontsize=14 if not place else 10
            )
        doc.new_page()
        return doc.tobytes()


@pytest_asyncio.fixture
async def new_paper(job_sessions, paper_storage):
    """A paper that was just added. Really committed, for the job's own session."""
    async with job_sessions() as db:
        user = User(username=f"u{uuid.uuid4().hex[:12]}")
        db.add(user)
        await db.commit()

    async def _new(data: bytes, **values) -> Pdf:
        async with job_sessions() as db:
            pdf = Pdf(
                id=uuid.uuid4(),
                user_id=user.id,
                filename=f"pdfs/{uuid.uuid4()}_2005.11401.pdf",
                **{"title": "2005.11401", **values},
            )
            await pdf_files.store(pdf, data, user, db)
            db.add(pdf)
            await db.commit()
        await find_details(pdf.id, user.id)
        async with job_sessions() as db:
            found = await db.get_one(Pdf, pdf.id)
            citation = await db.scalar(
                select(Citation).where(Citation.pdf_id == pdf.id)
            )
            return found, citation

    yield _new
    async with job_sessions() as db:
        await db.delete(await db.get(User, user.id))
        await db.commit()


async def test_a_new_paper_gets_its_details(new_paper, respx_mock):
    publisher(respx_mock, "10.48550/arXiv.2005.11401", f"<i>{RAG}</i>")
    pdf, citation = await new_paper(_pdf_saying(RAG, "arXiv:2005.11401v4 [cs.CL]"))
    assert (pdf.title, pdf.page_count) == (RAG, 2)
    assert pdf.doi == "10.48550/arXiv.2005.11401"
    assert (citation.authors, citation.year) == ("Patrick Lewis", 2020)
    assert citation.bibtex == "@article{their_key}"


async def test_a_cited_paper_is_not_mistaken_for_this_one(new_paper, respx_mock):
    publisher(respx_mock, "10.1145/3292500", "Attention Is All You Need")
    pdf, citation = await new_paper(_pdf_saying(RAG, "See doi 10.1145/3292500"))
    assert (pdf.title, pdf.doi, citation) == (RAG, None, None)


async def test_what_someone_typed_stays(new_paper, respx_mock):
    publisher(respx_mock, "10.1145/3292500", RAG)
    pdf, _ = await new_paper(
        _pdf_saying(RAG), title="My own title", doi="10.1145/3292500"
    )
    assert pdf.title == "My own title"


async def test_a_paper_nobody_knows_keeps_its_file_name(new_paper, respx_mock):
    respx_mock.route(host="api.semanticscholar.org").mock(side_effect=ConnectError("x"))
    pdf, citation = await new_paper(MINIMAL_PDF)
    assert (pdf.title, pdf.page_count, citation) == ("2005.11401", 1, None)
    broken, _ = await new_paper(b"%PDF-1.7 broken")
    assert (broken.title, broken.page_count) == ("2005.11401", None)


# --- changing ---------------------------------------------------------------


async def test_correcting_details(browser, paper, db_session, respx_mock):
    pdf = await paper("Wrong", doi="10.1/a")
    url = f"/v2/papers/{pdf.id}/details"
    empty = {"title": "Wrong", "authors": None, "year": None, "doi": "10.1/a"}
    assert (await browser.get(url)).json() == empty
    await browser.put(url, json=empty)
    assert (await db_session.scalars(select(Citation))).all() == []  # nothing changed

    typed = {"title": "Right", "authors": "Ada Lovelace", "year": 1843, "doi": None}
    assert (await browser.put(url, json=typed)).json() == typed
    (card,) = (await browser.get("/v2/papers")).json()["papers"]
    assert (card["title"], card["key"], card["doi"]) == ("Right", "lovelace1843", None)

    publisher(respx_mock, "10.1145/3292500", RAG)
    respx_mock.get("https://doi.org/10.1145/404").respond(404)
    found = await browser.post(f"{url}/look-up", json={"identifier": "10.1145/3292500"})
    assert found.json()["title"] == RAG
    # Saving what is there already must not throw away the publisher's entry.
    await browser.put(url, json=found.json())
    assert (await db_session.scalars(select(Citation.bibtex))).one() == (
        "@article{their_key}"
    )
    respx_mock.get("https://doi.org/10.1145/page").respond(html="<p>A page</p>")
    respx_mock.get("https://doi.org/10.1145/inside").respond(
        302, headers={"location": "http://127.0.0.1/secret"}
    )
    for doi, status in (
        ("10.1145/404", 404),
        ("10.1145/page", 502),
        ("10.1145/inside", 502),
        ("not a doi", 422),
    ):
        response = await browser.post(f"{url}/look-up", json={"identifier": doi})
        assert response.status_code == status


async def test_a_book_by_its_isbn(browser, paper, respx_mock):
    url = f"/v2/papers/{(await paper()).id}/details/look-up"
    books = respx_mock.get("https://openlibrary.org/api/books")
    book = {
        "title": "Deep Learning",
        "authors": [{"name": "Ian Goodfellow"}],
        "publish_date": "November 2016",
    }
    books.respond(json={"ISBN:9780262035613": book})
    found = await browser.post(url, json={"identifier": "ISBN 978-0-262-03561-3"})
    assert found.json() == {
        "title": "Deep Learning",
        "authors": "Ian Goodfellow",
        "year": 2016,
        "doi": None,
    }
    books.respond(json={})
    for isbn, status in (("9780262035613", 404), ("9780262035614", 422)):
        assert (
            await browser.post(url, json={"identifier": isbn})
        ).status_code == status


async def test_remembering_the_page(browser, paper, db_session):
    pdf = await paper(updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    for page, saved in ((7, 7), (99, 10)):
        response = await browser.put(f"/v2/papers/{pdf.id}/place", json={"page": page})
        assert response.status_code == 204
        await db_session.refresh(pdf)
        assert pdf.last_page == saved
    assert pdf.last_read_at is not None
    assert pdf.updated_at == datetime(2026, 1, 1, tzinfo=timezone.utc)


async def test_filing_papers(browser, paper, collection, db_session, test_user_2):
    one, two = await paper("one"), await paper("two")
    old, new = await collection("Old", one, two), await collection("New", one)
    insight = CollectionInsight(
        collection_id=uuid.UUID(new), user_id=one.user_id, kind="synthesis"
    )
    db_session.add(insight)
    await db_session.commit()

    change = {
        "paper_ids": [str(one.id), str(two.id)],
        "add_to": [new],
        "remove_from": [old],
    }
    url = "/v2/papers/collections"
    assert (await browser.post(url, json=change)).status_code == 204
    cards = (await browser.get("/v2/papers")).json()["papers"]
    assert [card["collections"] for card in cards] == [[new], [new]]
    await db_session.refresh(insight)
    assert insight.is_stale is True

    theirs = await collection("Theirs", user=test_user_2)
    their_paper = await paper(user=test_user_2)
    for wrong in ({"add_to": [theirs]}, {"paper_ids": [str(their_paper.id)]}):
        assert (await browser.post(url, json=change | wrong)).status_code == 404


async def test_deleting_many(browser, paper, db_session, monkeypatch, test_user_2):
    gone, stays = await paper("gone"), await paper("stays", github_sha="x")
    theirs = await paper("theirs", user=test_user_2)
    delete = pdf_files.delete

    async def refuse_older_ones(pdf, user, db):
        if pdf.github_sha:
            raise RuntimeError("GitHub is down")
        await delete(pdf, user, db)

    monkeypatch.setattr(pdf_files, "delete", refuse_older_ones)
    ids = [str(pdf.id) for pdf in (stays, gone, theirs)]
    result = await browser.post("/v2/papers/delete", json={"paper_ids": ids})
    assert result.json() == {"deleted": 1, "failed": 1}
    left = (await db_session.scalars(select(Pdf.title))).all()
    assert sorted(left) == ["stays", "theirs"]


async def test_exporting_bibtex(browser, paper, test_user_2):
    known = await paper(
        "Known",
        citation={
            "bibtex": "@article{https://doi.org/10.1/K_1,\n}",
            "authors": "Kaiming He",
            "csl_json": {"author": [{"given": "Kaiming", "family": "He"}]},
            "year": 2016,
        },
    )
    again = await paper(
        "Again",
        citation={"bibtex": "@misc{x,}", "authors": "He, K.; Sun, J.", "year": 2016},
    )
    bare = await paper("Bare", doi="10.1/b")
    theirs = await paper("Theirs", user=test_user_2)
    ids = [str(pdf.id) for pdf in (bare, known, again, theirs)]
    exported = await browser.post("/v2/papers/bibtex", json={"paper_ids": ids})
    assert exported.json()["bibtex"] == (
        "@misc{he2016,}\n\n"
        "@article{he2016b,\n}\n\n"
        "@article{unknown,\n  title  = {Bare},\n  doi    = {10.1/b},\n}\n"
    )


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "", None),
        ("POST", "file", None),
        ("GET", "details", None),
        ("PUT", "details", {"title": "x"}),
        ("POST", "details/look-up", {"identifier": "10.1145/1"}),
        ("PUT", "place", {"page": 1}),
    ],
)
async def test_papers_of_others_do_not_exist(
    method, path, body, browser, paper, test_user_2
):
    theirs = await paper(user=test_user_2)
    url = f"/v2/papers/{theirs.id}/{path}".rstrip("/")
    assert (await browser.request(method, url, json=body)).status_code == 404
