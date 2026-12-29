"""The ZIP file with everything someone has here."""

import io
import json
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from app.core.security import create_access_token
from app.db.models import (
    Annotation,
    AnnotationSet,
    ChatConversation,
    ChatMessage,
    Citation,
    Collection,
    CollectionInsight,
    Pdf,
    PdfCollection,
    PdfSummary,
    PdfTag,
    Tag,
)
from app.modules.account.archive import FileNames

NOW = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)
FILE = b"%PDF-1.7 " + bytes(range(256)) * 3000  # more than one piece


@pytest.fixture
async def library(concurrent_user, job_sessions, paper_storage):
    """Two papers in a collection, one with everything and one without its file."""
    user_id = concurrent_user.id
    async with job_sessions() as db:
        bert = Pdf(
            id=uuid.uuid4(),
            user_id=user_id,
            title='BERT: "Pre-training" of <Deep> Transformers',
            filename="pdfs/bert.pdf",
            page_count=16,
            last_page=3,
            uploaded_at=NOW,
        )
        bert.storage_key = f"u/{user_id}/{bert.id}.pdf"
        gone = Pdf(
            user_id=user_id,
            title="Its file is gone",
            filename="pdfs/gone.pdf",
            storage_key="u/nobody/gone.pdf",
            uploaded_at=NOW + timedelta(days=1),
        )
        linked = Pdf(
            user_id=user_id,
            title="A linked paper",
            filename="linked/1",
            source_url="https://example.org/paper",
            uploaded_at=NOW + timedelta(days=2),
        )
        mine = Collection(user_id=user_id, name="Chapter 2 / Models", position=0)
        tag = Tag(user_id=user_id, name="to cite")
        db.add_all([bert, gone, linked, mine, tag])
        await db.flush()
        paper_storage.put_object(Key=bert.storage_key, Body=FILE)

        ids = {"pdf_id": bert.id, "user_id": user_id}
        marks = AnnotationSet(**ids, name="My highlights", source="manual")
        about_paper = ChatConversation(**ids, title="How deep?", created_at=NOW)
        about_all = ChatConversation(
            user_id=user_id, collection_id=mine.id, title="All of them"
        )
        empty = ChatConversation(**ids, title="Never asked")
        db.add_all([marks, about_paper, about_all, empty])
        await db.flush()
        box = {"x": 0.1, "y": 0.2, "w": 0.5, "h": 0.02}
        db.add_all(
            [
                PdfCollection(pdf_id=bert.id, collection_id=mine.id),
                PdfCollection(pdf_id=gone.id, collection_id=mine.id),
                PdfTag(pdf_id=bert.id, tag_id=tag.id),
                Citation(
                    **ids,
                    bibtex="@article{devlin2018, title={BERT}}",
                    title="BERT",
                    authors="Jacob Devlin, Ming-Wei Chang",
                    year=2018,
                    doi="10.1/bert",
                ),
                PdfSummary(
                    **ids,
                    status="complete",
                    tldr="It reads both ways.",
                    result="80.5% on GLUE.",
                    key_claims=["Deeper is better."],
                    generated_at=NOW,
                ),
                Annotation(
                    set_id=marks.id,
                    page_number=3,
                    type="highlight",
                    rects=[box],
                    selected_text="masked language\nmodel",
                    note_content="Compare with GPT",
                    color="#3b82f6",
                ),
                ChatMessage(
                    conversation_id=about_paper.id,
                    role="user",
                    content="How many layers?",
                    created_at=NOW,
                ),
                ChatMessage(
                    conversation_id=about_paper.id,
                    role="assistant",
                    content="Twelve [p.3].",
                    created_at=NOW + timedelta(seconds=9),
                ),
                ChatMessage(
                    conversation_id=about_all.id, role="user", content="Which one?"
                ),
                CollectionInsight(
                    collection_id=mine.id,
                    user_id=user_id,
                    kind="synthesis",
                    status="complete",
                    generated_at=NOW,
                    payload={
                        "synthesis": "It started with [1].",
                        "themes": [{"name": "Depth", "description": "See [1]."}],
                        "papers": [{"pdf_id": str(bert.id), "title": "BERT"}],
                    },
                ),
            ]
        )
        await db.commit()


@pytest.fixture
async def export(library, concurrent_clients, concurrent_user):
    client, _ = concurrent_clients
    token = create_access_token(concurrent_user.id)
    headers = {"Authorization": f"Bearer {token}"}
    response = await client.get("/v2/account/export", headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"].startswith(
        'attachment; filename="paperstack-20'
    )
    with zipfile.ZipFile(io.BytesIO(response.content)) as file:
        assert file.testzip() is None
        yield file


BERT = "Devlin 2018 - BERT Pre-training of Deep Transformers"


async def test_what_is_in_it(export):
    assert sorted(export.namelist()) == [
        "README.txt",
        "collections/Chapter 2 Models.md",
        "library.json",
        "notes/A linked paper.md",
        f"notes/{BERT}.md",
        "notes/Its file is gone.md",
        f"papers/{BERT}.pdf",
        "references.bib",
    ]
    assert export.read(f"papers/{BERT}.pdf") == FILE
    assert (
        "@article{devlin2018, title={BERT}}" in export.read("references.bib").decode()
    )
    read_me = export.read("README.txt").decode()
    assert read_me.endswith(
        "We couldn't get the files of these papers:\n- Its file is gone\n"
    )


async def test_the_text_files(export):
    assert (
        export.read(f"notes/{BERT}.md").decode()
        == f"""\
# BERT: "Pre-training" of <Deep> Transformers

Jacob Devlin, Ming-Wei Chang, 2018{"  "}
https://doi.org/10.1/bert{"  "}
File: papers/{BERT}.pdf{"  "}
Tags: to cite{"  "}
Added on 30 December 2026

## Summary

It reads both ways.

**Result:** 80.5% on GLUE.

- Deeper is better.

## Highlights and notes

### Page 3

> masked language
> model

*Methods, in “My highlights”*

Compare with GPT

## Chats

### How deep? (30 December 2026)

**You:** How many layers?

**Paperstack:** Twelve [p.3].
"""
    )
    assert (
        export.read("collections/Chapter 2 Models.md").decode()
        == """\
# Chapter 2 / Models

## Papers

- BERT: "Pre-training" of <Deep> Transformers (Jacob Devlin, Ming-Wei Chang, 2018)
- Its file is gone

## Briefing

It started with [Devlin 2018].

### Themes

**Depth** See [Devlin 2018].

## Chats

### All of them ({now})

**You:** Which one?
""".replace("{now}", f"{datetime.now(timezone.utc):%-d %B %Y}")
    )


async def test_the_file_for_programs(export, concurrent_user):
    library = json.loads(export.read("library.json"))
    assert library["account"]["username"] == concurrent_user.username
    (collection,) = library["collections"]
    bert = next(p for p in library["papers"] if p["title"].startswith("BERT"))
    assert bert["pdf"] == f"papers/{BERT}.pdf"
    assert (bert["pages"], bert["last_page"]) == (16, 3)
    assert (bert["tags"], bert["collections"]) == (["to cite"], [collection["id"]])
    (highlight,) = bert["highlights"]["highlights"]
    assert highlight["color"] == "methods"
    assert highlight["boxes"] == [{"x": 0.1, "y": 0.2, "w": 0.5, "h": 0.02}]
    assert [message["role"] for message in bert["chats"][0]["messages"]] == [
        "user",
        "assistant",
    ]


async def test_an_empty_account(concurrent_clients, concurrent_user, job_sessions):
    client, _ = concurrent_clients
    token = create_access_token(concurrent_user.id)
    headers = {"Authorization": f"Bearer {token}"}
    response = await client.get("/v2/account/export", headers=headers)
    with zipfile.ZipFile(io.BytesIO(response.content)) as file:
        assert file.namelist() == ["references.bib", "library.json", "README.txt"]


def test_file_names():
    names = FileNames()
    assert names.make("../../etc/passwd") == "etc passwd"
    assert names.make("Same") == "Same"
    assert names.make("same") == "same (2)"
    assert names.make("...") == "Untitled"
    assert names.make("a word " * 40) == ("a word " * 17).strip()
    assert names.make("x" * 300) == "x" * 120
