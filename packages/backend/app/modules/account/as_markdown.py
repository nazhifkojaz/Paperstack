"""The text files of an export."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from itertools import groupby
from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from app.modules.account.export import (
        ExportedChat,
        ExportedCollection,
        ExportedPaper,
        ExportedSummary,
    )
    from app.modules.collections import Piece, Point
    from app.modules.reader import Highlight, HighlightList

_READ_ME = """\
Everything you keep in Paperstack, saved on {day}.

papers/          The PDF files.
notes/           A text file for each paper, with its summary, your highlights and
                 notes, and your chats about it.
collections/     A text file for each collection, with its papers, briefing and chats.
references.bib   All papers, for Zotero, Mendeley, LaTeX and others.
library.json     All of this in one file, for programs. It also has the place of each
                 highlight: "boxes" are parts of the page's width and height, from the
                 top left, before the page is turned.

The .md files are plain text. Any text editor opens them, and Markdown editors show
them with headings.

Not in here: your keys for OpenRouter and OpenCode, and the record of your calls to
models (when, which model, how much text).
"""


def read_me(now: datetime, missing: Sequence[str]) -> str:
    text = _READ_ME.format(day=_day(now))
    if missing:
        text += "\nWe couldn't get the files of these papers:\n"
        text += "".join(f"- {title}\n" for title in missing)
    return text


def paper(paper: ExportedPaper) -> str:
    about = [
        ", ".join(str(part) for part in (paper.authors, paper.year) if part),
        f"https://doi.org/{paper.doi}" if paper.doi else paper.source_url or "",
        f"File: {paper.pdf}" if paper.pdf else "",
        f"Tags: {', '.join(paper.tags)}" if paper.tags else "",
        f"Added on {_day(paper.added_at)}",
    ]
    return _join(
        f"# {paper.title}",
        "  \n".join(line for line in about if line),
        *(_summary(paper.summary) if paper.summary else ()),
        *_highlights(paper.highlights),
        *_chats(paper.chats),
    )


def collection(
    collection: ExportedCollection,
    papers: Sequence[ExportedPaper],
    names: Mapping[UUID, str],
) -> str:
    parts = [f"# {collection.name}"]
    if papers:
        parts.append("## Papers")
        parts.append("\n".join(f"- {_one_line(paper)}" for paper in papers))
    if briefing := collection.briefing:
        parts.append("## Briefing")
        parts.extend(_pieces(paragraph, names) for paragraph in briefing.text)
        for heading, points in (
            ("Themes", briefing.themes),
            ("Where they disagree", briefing.disagreements),
            ("What is missing", briefing.gaps),
            ("What builds on what", briefing.lineages),
        ):
            if points:
                parts.append(f"### {heading}")
                parts.extend(_point(point, names) for point in points)
    return _join(*parts, *_chats(collection.chats))


def _one_line(paper: ExportedPaper) -> str:
    about = ", ".join(str(part) for part in (paper.authors, paper.year) if part)
    return f"{paper.title} ({about})" if about else paper.title


def _summary(summary: ExportedSummary) -> Iterable[str]:
    yield "## Summary"
    if summary.tldr:
        yield summary.tldr
    for name, text in (
        ("Problem", summary.problem),
        ("Method", summary.method),
        ("Data", summary.dataset),
        ("Result", summary.result),
        ("Contribution", summary.contribution),
    ):
        if text:
            yield f"**{name}:** {text}"
    if summary.key_claims:
        yield "\n".join(f"- {claim}" for claim in summary.key_claims)


def _highlights(found: HighlightList) -> Iterable[str]:
    if not found.highlights:
        return
    labels = {color.color: color.label for color in found.colors}
    sets = {set_.id: set_.name for set_ in found.sets}
    yield "## Highlights and notes"
    for page, highlights in groupby(found.highlights, key=lambda one: one.page):
        yield f"### Page {page}"
        for one in highlights:
            yield _highlight(one, labels[one.color], sets.get(one.set_id))


def _highlight(one: Highlight, label: str, set_name: str | None) -> str:
    quote = one.text or {"area": "(part of the page)"}.get(one.kind, "")
    where = f"{label}, in “{set_name}”" if set_name else label
    return _join(
        "\n".join(f"> {line}" for line in quote.splitlines()),
        f"*{where}*",
        one.note or "",
        f"**Explanation:** {one.explanation}" if one.explanation else "",
        f"**In other words:** {one.paraphrase}" if one.paraphrase else "",
    ).rstrip("\n")


def _chats(chats: Sequence[ExportedChat]) -> Iterable[str]:
    if chats:
        yield "## Chats"
    for chat in chats:
        yield f"### {chat.title or 'Chat'} ({_day(chat.started_at)})"
        for message in chat.messages:
            who = "You" if message.role == "user" else "Paperstack"
            yield f"**{who}:** {message.text}"


def _point(point: Point, names: Mapping[UUID, str]) -> str:
    return f"**{point.title}** {_pieces(point.text, names)}"


def _pieces(pieces: Sequence[Piece], names: Mapping[UUID, str]) -> str:
    return "".join(
        f"[{names.get(piece.paper_id, 'a deleted paper')}]"
        if piece.paper_id
        else piece.text
        for piece in pieces
    )


def _join(*parts: str) -> str:
    return "\n\n".join(part for part in parts if part) + "\n"


def _day(when: datetime) -> str:
    return f"{when.day} {when:%B %Y}"
