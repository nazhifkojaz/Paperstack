"""Highlights and notes on a paper, and the sets they are in."""

from collections.abc import Sequence
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.colors import (
    COLOR_HEX,
    COLOR_NAMES,
    DEFAULT_COLOR_LABELS,
    ColorName,
    color_name,
)
from app.db.models import Annotation, AnnotationSet, Pdf, PdfChunk, User
from app.services.legacy_notes import split_note
from app.utils.markdown import without_emphasis

Fraction = Annotated[float, Field(ge=0, le=1)]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
]
Label = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)
]
# The words around a highlight, to find it again should its place ever be lost.
Context = Annotated[str, Field(max_length=200)]


class Box(BaseModel):
    """Part of a page: fractions of its width and height, from the top left, before
    the page is turned."""

    x: Fraction
    y: Fraction
    w: Fraction
    h: Fraction


Boxes = Annotated[list[Box], Field(min_length=1, max_length=500)]


class HighlightSet(BaseModel):
    id: UUID
    name: str
    is_auto: bool


class HighlightColor(BaseModel):
    color: ColorName
    label: str  # what this user calls it


class Highlight(BaseModel):
    id: UUID
    set_id: UUID
    page: int
    kind: Literal["text", "area", "pin"]
    boxes: list[Box]  # empty if nobody has found its place on the page yet
    text: str | None
    color: ColorName
    note: str | None
    explanation: str | None
    paraphrase: str | None


class HighlightList(BaseModel):
    colors: list[HighlightColor]
    sets: list[HighlightSet]  # the oldest first
    highlights: list[Highlight]  # in the order of the pages


class NewHighlight(BaseModel):
    page: int = Field(ge=1, le=100_000)
    boxes: Boxes
    text: str | None = Field(None, max_length=20_000)  # none for part of a picture
    before: Context = ""
    after: Context = ""
    color: ColorName
    set_id: UUID | None = None  # by default the newest one that isn't automatic


class HighlightChange(BaseModel):
    """What to change. Anything left out stays as it is."""

    color: ColorName | None = None
    note: str | None = Field(None, max_length=50_000)
    set_id: UUID | None = None


class FoundPlace(BaseModel):
    id: UUID
    page: int = Field(ge=1, le=100_000)
    boxes: Boxes
    before: Context = ""
    after: Context = ""


class Section(BaseModel):
    title: str
    level: int
    page: int


# --- reading ----------------------------------------------------------------

_KINDS: dict[str, Literal["text", "area", "pin"]] = {"rect": "area", "note": "pin"}


async def read_highlights(db: AsyncSession, user: User, pdf: Pdf) -> HighlightList:
    sets = (
        await db.scalars(
            select(AnnotationSet)
            .where(AnnotationSet.pdf_id == pdf.id)
            .order_by(AnnotationSet.created_at, AnnotationSet.id)
        )
    ).all()
    rows = await db.execute(
        select(Annotation, AnnotationSet.color)
        .join(AnnotationSet, AnnotationSet.id == Annotation.set_id)
        .where(AnnotationSet.pdf_id == pdf.id)
        .order_by(Annotation.created_at, Annotation.id)
    )
    highlights = [as_highlight(row, set_color) for row, set_color in rows.tuples()]
    return HighlightList(
        colors=read_colors(user),
        sets=[as_set(row) for row in sets],
        highlights=sorted(highlights, key=_place_in_paper),
    )


def read_colors(user: User) -> list[HighlightColor]:
    labels: dict[str, str] = {**DEFAULT_COLOR_LABELS, **(user.color_labels or {})}
    return [
        HighlightColor(color=name, label=labels[COLOR_HEX[name]])
        for name in COLOR_NAMES
    ]


def as_set(row: AnnotationSet) -> HighlightSet:
    return HighlightSet(
        id=row.id, name=row.name, is_auto=row.source == "auto_highlight"
    )


def as_highlight(row: Annotation, set_color: str | None = None) -> Highlight:
    note, old_explanation = split_note(row.note_content)
    text = row.selected_text
    if text and "category" in (row.ann_metadata or {}):
        text = without_emphasis(text)  # an automatic one, as models used to be quoted
    return Highlight(
        id=row.id,
        set_id=row.set_id,
        page=row.page_number,
        kind=_KINDS.get(row.type, "text"),
        boxes=[
            Box(**{side: min(1, max(0, rect.get(side, 0))) for side in "xywh"})
            for rect in row.rects
        ],
        text=text,
        color=color_name(row.color or set_color),
        note=note,
        explanation=_ai_text(row, "ai_explanation") or old_explanation,
        paraphrase=_ai_text(row, "ai_paraphrase"),
    )


def _ai_text(row: Annotation, name: str) -> str | None:
    """What the current site's Explain and Paraphrase saved with a highlight."""
    metadata: dict[str, Any] = row.ann_metadata or {}
    saved = metadata.get(name)
    if not isinstance(saved, dict):
        return None
    content = cast(dict[str, Any], saved).get("content")
    return content if isinstance(content, str) and content else None


def _place_in_paper(highlight: Highlight) -> tuple[int, float, float]:
    if not highlight.boxes:
        return highlight.page, 2, 0  # after the ones we can point at
    first = highlight.boxes[0]
    return highlight.page, first.y, first.x


async def read_sections(db: AsyncSession, pdf: Pdf) -> list[Section]:
    """The headings we found while indexing, for PDFs without an outline."""
    rows = await db.execute(
        select(PdfChunk.section_title, PdfChunk.section_level, PdfChunk.page_number)
        .where(PdfChunk.pdf_id == pdf.id, PdfChunk.section_title.is_not(None))
        .order_by(PdfChunk.chunk_index)
    )
    sections: list[Section] = []
    for title, level, page in rows.tuples():
        if title and (not sections or sections[-1].title != title):
            sections.append(Section(title=title, level=level or 1, page=page))
    return sections


# --- changing ---------------------------------------------------------------


async def add_highlight(db: AsyncSession, pdf: Pdf, new: NewHighlight) -> Highlight:
    set_ = (
        await own_set(db, pdf.user_id, new.set_id, pdf_id=pdf.id)
        if new.set_id
        else await _usual_set(db, pdf)
    )
    row = Annotation(
        set_id=set_.id,
        page_number=new.page,
        type="highlight" if new.text else "rect",
        rects=[box.model_dump() for box in new.boxes],
        selected_text=new.text,
        color=COLOR_HEX[new.color],
        ann_metadata=_anchor(new.text, new.before, new.after, "selection"),
    )
    db.add(row)
    await db.flush()
    return as_highlight(row)


async def change_highlight(
    db: AsyncSession, row: Annotation, user_id: UUID, change: HighlightChange
) -> Highlight:
    set_ = await db.get_one(AnnotationSet, row.set_id)
    if change.color:
        row.color = COLOR_HEX[change.color]
    if "note" in change.model_fields_set:
        _, old_explanation = split_note(row.note_content)
        if old_explanation and not _ai_text(row, "ai_explanation"):
            row.ann_metadata = {
                **(row.ann_metadata or {}),
                "ai_explanation": {"content": old_explanation},
            }
        row.note_content = (change.note or "").strip() or None
    if change.set_id:
        set_ = await own_set(db, user_id, change.set_id, pdf_id=set_.pdf_id)
        row.set_id = set_.id
    await db.flush()
    return as_highlight(row, set_.color)


async def save_places(db: AsyncSession, pdf: Pdf, found: Sequence[FoundPlace]) -> None:
    """Automatic highlights come as a quote only. The reader looks up where on the
    page that is, and saves it here. One that has a place already keeps it."""
    places = {place.id: place for place in found}
    rows = await db.scalars(
        select(Annotation)
        .join(AnnotationSet)
        .where(AnnotationSet.pdf_id == pdf.id, Annotation.id.in_(places))
        .with_for_update(of=Annotation)
    )
    for row in rows:
        if row.rects:
            continue
        place = places[row.id]
        row.page_number = place.page
        row.rects = [box.model_dump() for box in place.boxes]
        row.ann_metadata = {
            **(row.ann_metadata or {}),
            **_anchor(row.selected_text, place.before, place.after, "placed"),
        }


def _anchor(text: str | None, before: str, after: str, method: str) -> dict[str, Any]:
    """In the current site's format. It shows the boxes as they are, because there
    are no text offsets in here."""
    if not text:
        return {}
    return {
        "selector_version": 1,
        "quote": {"exact": text, "prefix": before, "suffix": after},
        "resolver": {"method": method},
    }


async def own_set(
    db: AsyncSession, user_id: UUID, set_id: UUID, *, pdf_id: UUID | None = None
) -> AnnotationSet:
    set_ = await db.get(AnnotationSet, set_id)
    if (
        set_ is None
        or set_.user_id != user_id
        or (pdf_id is not None and set_.pdf_id != pdf_id)
    ):
        raise HTTPException(status_code=404, detail="Set not found")
    return set_


async def _usual_set(db: AsyncSession, pdf: Pdf) -> AnnotationSet:
    # Locked, so that two highlights at the same time don't make a set each.
    await db.execute(select(Pdf.id).where(Pdf.id == pdf.id).with_for_update())
    set_ = await db.scalar(
        select(AnnotationSet)
        .where(
            AnnotationSet.pdf_id == pdf.id,
            AnnotationSet.source.is_distinct_from("auto_highlight"),
        )
        .order_by(AnnotationSet.created_at.desc())
        .limit(1)
    )
    if set_ is None:
        set_ = new_set(pdf, "My highlights")
        db.add(set_)
        await db.flush()
    return set_


def new_set(pdf: Pdf, name: str) -> AnnotationSet:
    return AnnotationSet(
        pdf_id=pdf.id,
        user_id=pdf.user_id,
        name=name,
        color=COLOR_HEX["highlights"],
        source="manual",
    )
