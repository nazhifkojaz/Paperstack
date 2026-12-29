"""The new app's reader: highlights, notes, and explaining passages of a paper."""

import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.constants.colors import COLOR_HEX, VALID_ANNOTATION_COLORS, color_name
from app.db.models import (
    Annotation,
    AnnotationSet,
    ChatConversation,
    Pdf,
    PdfChunk,
    UsageEvent,
)
from app.services.embedding_service import EmbeddingService
from app.services.exceptions import QuotaExhaustedError
from app.services.indexing_service import IndexingService
from app.services.legacy_notes import split_note
from app.services.llm_service import LLMService, TokenUsage
from app.services.quota_service import quota_service

BOX = {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.02}
OLD_EXPLANATION = "[AI Explanation — 2026-04-25 13:20 UTC]\nBecause of recall."


@pytest.fixture
def marks(db_session):
    """Adds a set to a paper, with these highlights in it."""
    count = 0

    async def _marks(
        pdf: Pdf, *rows: dict, name: str = "Set", source: str | None = "manual"
    ) -> tuple[AnnotationSet, list[Annotation]]:
        nonlocal count
        count += 1
        created = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=count)
        set_ = AnnotationSet(
            pdf_id=pdf.id,
            user_id=pdf.user_id,
            name=name,
            source=source,
            color="#a855f7",
            created_at=created,
        )
        db_session.add(set_)
        await db_session.flush()
        annotations = [
            Annotation(
                **{
                    "set_id": set_.id,
                    "page_number": 1,
                    "type": "highlight",
                    "rects": [BOX],
                    "selected_text": "some words",
                    **row,
                }
            )
            for row in rows
        ]
        db_session.add_all(annotations)
        await db_session.commit()
        return set_, annotations

    return _marks


def _new(**values) -> dict:
    return {"page": 2, "boxes": [BOX], "text": "words", "color": "methods", **values}


# --- reading ----------------------------------------------------------------


def test_every_colour_has_a_name():
    assert set(COLOR_HEX.values()) == VALID_ANNOTATION_COLORS
    assert color_name("#22C55E") == color_name("#22c55e") == "findings"
    assert color_name("#ff0000") == "important"
    assert color_name("#123456") == color_name(None) == "highlights"


def test_old_notes_with_an_explanation_in_them():
    newer = OLD_EXPLANATION.replace("recall", "precision")
    both = f"Mine.\n\n{OLD_EXPLANATION}\n\n{newer}"
    assert split_note(both) == ("Mine.", "Because of precision.")
    assert split_note(OLD_EXPLANATION) == (None, "Because of recall.")
    assert split_note("Mine.") == ("Mine.", None)
    assert split_note(None) == (None, None)

    started = time.perf_counter()
    for hostile in ("\n", " ", "[AI Explanation -", "\n\n[AI Explanation - x]"):
        split_note(OLD_EXPLANATION + hostile * 100_000 + "x")
    assert time.perf_counter() - started < 1


async def test_everything_the_reader_shows(browser, paper, marks, test_user):
    pdf = await paper()
    test_user.color_labels = {"#3b82f6": "How"}
    mine, (low, high, box) = await marks(
        pdf,
        {"page_number": 2, "rects": [{**BOX, "y": 0.8}], "note_content": "Hm."},
        {"page_number": 2, "color": "#3b82f6", "note_content": OLD_EXPLANATION},
        {"type": "rect", "selected_text": None, "rects": [{**BOX, "x": -0.01}]},
        name="Mine",
    )
    auto, (unplaced,) = await marks(
        pdf,
        {
            "rects": [],
            "color": "#22c55e",
            "selected_text": "**Results** where _dk_ is large",
            "ann_metadata": {
                "category": "findings",
                "ai_explanation": {"content": "It says so."},
                "ai_paraphrase": {"content": "In short."},
            },
        },
        name="Findings",
        source="auto_highlight",
    )

    shown = (await browser.get(f"/v2/papers/{pdf.id}/highlights")).json()

    assert shown["colors"][:3] == [
        {"color": "findings", "label": "Findings"},
        {"color": "methods", "label": "How"},
        {"color": "definitions", "label": "Definitions"},
    ]
    assert len(shown["colors"]) == 8
    assert shown["sets"] == [
        {"id": str(mine.id), "name": "Mine", "is_auto": False},
        {"id": str(auto.id), "name": "Findings", "is_auto": True},
    ]
    texts = [row["text"] for row in shown["highlights"]]
    assert "Results where dk is large" in texts
    # In reading order, and what has no place yet comes after the rest of its page.
    ids = [str(row.id) for row in (box, unplaced, high, low)]
    assert [row["id"] for row in shown["highlights"]] == ids
    area, found, second, first = shown["highlights"]
    assert area == {
        "id": str(box.id),
        "set_id": str(mine.id),
        "page": 1,
        "kind": "area",
        "boxes": [{**BOX, "x": 0}],
        "text": None,
        "color": "definitions",  # its set's
        "note": None,
        "explanation": None,
        "paraphrase": None,
    }
    assert (found["boxes"], found["color"]) == ([], "findings")
    assert (found["explanation"], found["paraphrase"]) == ("It says so.", "In short.")
    assert (second["note"], second["explanation"]) == (None, "Because of recall.")
    assert (first["kind"], first["note"]) == ("text", "Hm.")


async def test_the_papers_headings(browser, paper, db_session):
    pdf = await paper()
    headings = [(None, None), ("Intro", 1), ("Intro", 1), ("Data", 2), ("Intro", None)]
    for place, (title, level) in enumerate(headings):
        db_session.add(
            PdfChunk(
                pdf_id=pdf.id,
                user_id=pdf.user_id,
                chunk_index=place,
                page_number=place + 1,
                end_page_number=place + 1,
                content="text",
                section_title=title,
                section_level=level,
            )
        )
    await db_session.commit()
    sections = (await browser.get(f"/v2/papers/{pdf.id}/sections")).json()
    assert [tuple(section.values()) for section in sections] == [
        ("Intro", 1, 2),
        ("Data", 2, 4),
        ("Intro", 1, 5),
    ]


# --- changing ---------------------------------------------------------------


async def test_highlighting(browser, paper, marks, db_session):
    pdf = await paper()
    url = f"/v2/papers/{pdf.id}/highlights"

    # The first one makes a set to be in, and the next one joins it.
    first = await browser.post(url, json=_new(before="the ", after=" of"))
    assert first.status_code == 201
    second = (await browser.post(url, json=_new(text=None))).json()
    assert (second["kind"], second["set_id"]) == ("area", first.json()["set_id"])

    row = await db_session.get_one(Annotation, uuid.UUID(first.json()["id"]))
    assert (row.type, row.color) == ("highlight", COLOR_HEX["methods"])
    # The current site draws the boxes as they are only without a text range.
    assert row.ann_metadata == {
        "selector_version": 1,
        "quote": {"exact": "words", "prefix": "the ", "suffix": " of"},
        "resolver": {"method": "selection"},
    }

    # Never in an automatic set by itself, but anywhere the reader says.
    older, _ = await marks(pdf, name="Older")
    auto, _ = await marks(pdf, name="Auto", source="auto_highlight")
    third = (await browser.post(url, json=_new())).json()
    assert third["set_id"] == first.json()["set_id"]
    chosen = (await browser.post(url, json=_new(set_id=str(older.id)))).json()
    assert chosen["set_id"] == str(older.id)


@pytest.mark.parametrize(
    "wrong",
    [
        {"boxes": []},
        {"boxes": [{**BOX, "x": 1.2}]},
        {"page": 0},
        {"color": "#22c55e"},
        {"text": "x" * 20_001},
    ],
)
async def test_highlights_that_make_no_sense(wrong, browser, paper):
    pdf = await paper()
    url = f"/v2/papers/{pdf.id}/highlights"
    assert (await browser.post(url, json=_new(**wrong))).status_code == 422


async def test_changing_a_highlight(browser, paper, marks, db_session):
    pdf = await paper()
    _, (row,) = await marks(pdf, {"note_content": f"Old.\n\n{OLD_EXPLANATION}"})
    other, _ = await marks(pdf, name="Other")
    url = f"/v2/highlights/{row.id}"

    # A new note doesn't lose the explanation that used to be part of it.
    changed = (await browser.patch(url, json={"note": " New. "})).json()
    assert (changed["note"], changed["explanation"]) == ("New.", "Because of recall.")
    changed = (await browser.patch(url, json={"color": "important"})).json()
    assert (changed["note"], changed["color"]) == ("New.", "important")
    changed = (await browser.patch(url, json={"set_id": str(other.id)})).json()
    assert changed["set_id"] == str(other.id)
    changed = (await browser.patch(url, json={"note": None})).json()
    assert (changed["note"], changed["explanation"]) == (None, "Because of recall.")

    assert (await browser.delete(url)).status_code == 204
    assert await db_session.scalar(select(func.count()).select_from(Annotation)) == 0


async def test_automatic_highlights_get_their_place_once(
    browser, paper, marks, db_session
):
    pdf = await paper()
    _, (new, placed) = await marks(
        pdf,
        {"rects": [], "ann_metadata": {"category": "findings"}},
        {"page_number": 7},
        source="auto_highlight",
    )
    elsewhere, (other,) = await marks(await paper("Another"), {"rects": []})
    found = [
        {"id": str(row.id), "page": 3, "boxes": [BOX], "before": "a ", "after": " b"}
        for row in (new, placed, other)
    ]
    url = f"/v2/papers/{pdf.id}/highlights/places"
    assert (await browser.post(url, json=found)).status_code == 204

    for row in (new, placed, other):
        await db_session.refresh(row)
    assert (new.page_number, new.rects) == (3, [BOX])
    assert new.ann_metadata["category"] == "findings"
    assert new.ann_metadata["quote"]["exact"] == "some words"
    assert placed.page_number == 7
    assert other.rects == []


async def test_sets(browser, paper, marks, db_session):
    pdf = await paper()
    url = f"/v2/papers/{pdf.id}/highlight-sets"
    added = await browser.post(url, json={"name": " For the review "})
    assert added.status_code == 201
    set_ = added.json()
    assert (set_["name"], set_["is_auto"]) == ("For the review", False)
    assert (await browser.post(url, json={"name": "  "})).status_code == 422

    await browser.post(f"/v2/papers/{pdf.id}/highlights", json=_new())
    url = f"/v2/highlight-sets/{set_['id']}"
    renamed = (await browser.patch(url, json={"name": "Review"})).json()
    assert renamed == {**set_, "name": "Review"}
    assert (await browser.delete(url)).status_code == 204
    shown = (await browser.get(f"/v2/papers/{pdf.id}/highlights")).json()
    assert (shown["sets"], shown["highlights"]) == ([], [])


async def test_naming_a_colour(browser, test_user, db_session):
    url = "/v2/highlight-colors/follow_up"
    colors = (await browser.put(url, json={"label": "Read next"})).json()
    assert colors[-1] == {"color": "follow_up", "label": "Read next"}
    assert colors[0]["label"] == "Findings"
    await db_session.refresh(test_user)
    assert test_user.color_labels == {"#00FFFF": "Read next"}
    assert (await browser.put(url, json={"label": ""})).status_code == 422
    unknown = await browser.put("/v2/highlight-colors/mauve", json={"label": "x"})
    assert unknown.status_code == 422


async def test_what_belongs_to_others_does_not_exist(
    browser, paper, marks, test_user_2, db_session
):
    theirs = await paper(user=test_user_2)
    their_set, (their_row,) = await marks(theirs, {})
    mine = await paper()
    _, (my_row,) = await marks(mine, {})
    other_paper, _ = await marks(await paper("Another"))

    for method, path, body in (
        ("GET", f"papers/{theirs.id}/highlights", None),
        ("GET", f"papers/{theirs.id}/sections", None),
        ("POST", f"papers/{theirs.id}/highlights", _new()),
        ("POST", f"papers/{theirs.id}/highlight-sets", {"name": "x"}),
        (
            "POST",
            f"papers/{theirs.id}/highlights/places",
            [{"id": str(their_row.id), "page": 1, "boxes": [BOX]}],
        ),
        ("PATCH", f"highlights/{their_row.id}", {"note": "x"}),
        ("DELETE", f"highlights/{their_row.id}", None),
        ("PATCH", f"highlight-sets/{their_set.id}", {"name": "x"}),
        ("DELETE", f"highlight-sets/{their_set.id}", None),
        # Mine, but in a set of theirs or of another paper.
        ("POST", f"papers/{mine.id}/highlights", _new(set_id=str(their_set.id))),
        ("POST", f"papers/{mine.id}/highlights", _new(set_id=str(other_paper.id))),
        ("PATCH", f"highlights/{my_row.id}", {"set_id": str(their_set.id)}),
        ("PATCH", f"highlights/{my_row.id}", {"set_id": str(other_paper.id)}),
    ):
        response = await browser.request(method, f"/v2/{path}", json=body)
        assert response.status_code == 404, (method, path)
    count = select(func.count()).select_from(Annotation)
    assert await db_session.scalar(count) == 2


# --- explaining and paraphrasing ---------------------------------------------


@pytest.fixture
def model(monkeypatch):
    """A model that answers with these words, and what it was asked."""
    asked: list[dict] = []

    async def stream_llm(self, provider, **call):
        asked.append({"provider": provider, **call})
        self.last_stream_usage = TokenUsage(input_tokens=900, output_tokens=100)
        for word in ("It ", "says ", "so [p.2]."):
            yield word

    async def embed_query(self, text):
        return [0.1] * 1024

    async def is_indexed(self, *args, **kwargs):
        return None

    monkeypatch.setattr("app.core.config.settings.OPENCODE_API_KEY", "key")
    monkeypatch.setattr("app.core.config.settings.RERANKER_MODEL", "")
    monkeypatch.setattr(LLMService, "stream_llm", stream_llm)
    monkeypatch.setattr(EmbeddingService, "embed_query", embed_query)
    monkeypatch.setattr(IndexingService, "ensure_indexed", is_indexed)
    return asked


@pytest_asyncio.fixture
async def chat(db_session, paper, test_user):
    """A paper with some indexed text, and an empty conversation about it."""
    pdf = await paper(chunks=((2, "Recall went up.", [0.1] * 1024),))
    conversation = ChatConversation(user_id=test_user.id, pdf_id=pdf.id)
    db_session.add(conversation)
    await db_session.commit()
    return pdf, conversation


def _events(response) -> list[dict]:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    return [json.loads(part[6:]) for part in response.text.split("\n\n") if part]


async def _credits(browser) -> float:
    return (await browser.get("/v1/auto-highlight/quota")).json()["credits_remaining"]


async def test_explaining_a_passage(browser, chat, model, db_session):
    _, conversation = chat
    before = await _credits(browser)

    response = await browser.post(
        f"/v2/conversations/{conversation.id}/passages",
        json={"task": "explain", "text": "a recall of\n71%", "page": 2},
    )

    *words, done = _events(response)
    assert "".join(event["token"] for event in words) == "It says so [p.2]."
    assert [source["page_number"] for source in done["context_chunks"]] == [2]
    (call,) = model
    assert "Recall went up." in call["system_prompt"]
    assert '"a recall of\n71%"' in call["messages"][0]["content"]

    messages = await browser.get(f"/v1/chat/conversations/{conversation.id}/messages")
    assert [(m["role"], m["content"]) for m in messages.json()] == [
        ("user", "Explain this\n\n> a recall of 71% (p. 2)"),
        ("assistant", "It says so [p.2]."),
    ]
    await db_session.refresh(conversation)
    assert conversation.title == "Explain this: a recall of\n71%"

    assert await _credits(browser) < before
    (used,) = (await db_session.scalars(select(UsageEvent))).all()
    assert (used.feature, used.key_mode) == ("explain_paraphrase", "app")


async def test_a_paraphrase_is_kept_with_its_highlight(
    browser, chat, marks, model, db_session
):
    pdf, conversation = chat
    _, (row,) = await marks(pdf, {"note_content": "Mine.", "ann_metadata": {"a": 1}})

    response = await browser.post(
        f"/v2/conversations/{conversation.id}/passages",
        json={
            "task": "plain",
            "text": "some words",
            "page": 1,
            "highlight_id": str(row.id),
        },
    )

    assert _events(response)[-1]["context_chunks"] == []
    assert "plain language" in model[0]["system_prompt"]
    listed = (await browser.get(f"/v2/papers/{pdf.id}/highlights")).json()
    assert listed["highlights"][0]["paraphrase"] == "It says so [p.2]."
    assert listed["highlights"][0]["note"] == "Mine."
    await db_session.refresh(row)
    assert row.ann_metadata["a"] == 1


async def test_a_passage_needs_credits(browser, chat, model, monkeypatch):
    _, conversation = chat
    monkeypatch.setattr(
        quota_service, "check_credits", AsyncMock(side_effect=QuotaExhaustedError("No"))
    )
    response = await browser.post(
        f"/v2/conversations/{conversation.id}/passages",
        json={"task": "same", "text": "words", "page": 1},
    )
    assert response.status_code == 402
    assert model == []
    messages = await browser.get(f"/v1/chat/conversations/{conversation.id}/messages")
    assert messages.json() == []


async def test_passages_of_somebody_else(
    browser, chat, marks, model, db_session, paper, test_user_2
):
    _, conversation = chat
    theirs = await paper(user=test_user_2)
    _, (highlight,) = await marks(theirs, {})
    their_chat = ChatConversation(user_id=test_user_2.id, pdf_id=theirs.id)
    # A conversation only holds the id of its paper.
    about_theirs = ChatConversation(user_id=conversation.user_id, pdf_id=theirs.id)
    db_session.add_all([their_chat, about_theirs])
    await db_session.commit()

    passage = {"task": "explain", "text": "words", "page": 1}
    for chat_id, extra in (
        (their_chat.id, {}),
        (about_theirs.id, {}),
        (conversation.id, {"highlight_id": str(highlight.id)}),
    ):
        response = await browser.post(
            f"/v2/conversations/{chat_id}/passages", json={**passage, **extra}
        )
        assert response.status_code == 404
    assert model == []
