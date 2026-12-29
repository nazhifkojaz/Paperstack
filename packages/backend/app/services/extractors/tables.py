"""Make the tables of papers readable for the extractor.

Papers print tables with a few horizontal rules and no vertical ones, while the
extractor only recognises a full grid. ``complete_grids`` finds these tables by
their rules and their "Table 3" caption, works out rows and columns from the
position of the words, and draws the missing lines on the page in memory.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

import pymupdf

_CAPTION = re.compile(r"(supplementary |extended data )?tab(le|\.)\s*[\dIVXSA]", re.I)
_MIN_WIDTH = 80  # points; shorter rules are fractions or underlines
_CAPTION_DISTANCE = 40
_MAX_RULES = 200  # a page with more has a plot on it, not a table

Span = tuple[float, float]


@dataclass(frozen=True, slots=True)
class _Row:
    top: float
    bottom: float
    cells: tuple[Span, ...]  # where each piece of text starts and ends


def complete_grids(document: pymupdf.Document) -> int:
    """Draw the missing lines of every table found. Returns how many there were."""
    found = 0
    for number in range(document.page_count):
        page = document.load_page(number)
        captions = [] if page.rotation else _captions(page)
        if not captions:
            continue
        for area in _areas_between_rules(page, captions):
            rows = _rows(page, area)
            columns = _column_breaks(rows, area)
            if len(rows) >= 3 and columns:
                _draw_grid(page, area, rows, columns)
                found += 1
    return found


def _captions(page: pymupdf.Page) -> list[pymupdf.Rect]:
    blocks = cast(list[tuple[Any, ...]], page.get_text("blocks"))
    return [
        pymupdf.Rect(block[:4]) for block in blocks if _CAPTION.match(block[4].strip())
    ]


def _areas_between_rules(
    page: pymupdf.Page, captions: list[pymupdf.Rect]
) -> list[pymupdf.Rect]:
    """The space between the first and last of the rules that line up."""
    rules, uprights = _lines(page)
    if len(rules) > _MAX_RULES:
        return []
    groups: list[list[pymupdf.Rect]] = []
    for rule in rules:
        for group in groups:
            last = group[-1]
            lines_up = abs(last.x0 - rule.x0) < 3 and abs(last.x1 - rule.x1) < 3
            if lines_up and not _any_between(captions, last, rule):
                group.append(rule)
                break
        else:
            groups.append([rule])

    areas: list[pymupdf.Rect] = []
    for group in groups:
        area = pymupdf.Rect(group[0].x0, group[0].y0, group[-1].x1, group[-1].y1)
        if len(group) < 2 or area.height < 15:
            continue
        if any(upright.intersects(area) for upright in uprights):
            continue  # a grid already
        if any(_is_near(caption, area) for caption in captions):
            areas.append(area)
    return areas


def _lines(page: pymupdf.Page) -> tuple[list[pymupdf.Rect], list[pymupdf.Rect]]:
    """Horizontal rules from top to bottom, and vertical lines."""
    rules: list[pymupdf.Rect] = []
    uprights: list[pymupdf.Rect] = []
    for drawing in cast(list[dict[str, Any]], page.get_cdrawings()):
        rect = pymupdf.Rect(drawing["rect"])
        if rect.height < 2 and rect.width >= _MIN_WIDTH:
            rules.append(rect)
        elif rect.width < 2 and rect.height > 5:
            uprights.append(rect)
    return sorted(rules, key=lambda rule: rule.y0), uprights


def _any_between(
    captions: list[pymupdf.Rect], upper: pymupdf.Rect, lower: pymupdf.Rect
) -> bool:
    return any(
        upper.y0 < (caption.y0 + caption.y1) / 2 < lower.y0
        and caption.x0 < upper.x1
        and caption.x1 > upper.x0
        for caption in captions
    )


def _is_near(caption: pymupdf.Rect, area: pymupdf.Rect) -> bool:
    beside = caption.x0 < area.x1 and caption.x1 > area.x0
    above = -5 < area.y0 - caption.y1 < _CAPTION_DISTANCE
    below = -5 < caption.y0 - area.y1 < _CAPTION_DISTANCE
    return beside and (above or below)


def _rows(page: pymupdf.Page, area: pymupdf.Rect) -> list[_Row]:
    words = [
        cast(tuple[float, float, float, float], word[:4])
        for word in cast(list[tuple[Any, ...]], page.get_text("words"))
        if area.y0 - 1 < (word[1] + word[3]) / 2 < area.y1 + 1
        and area.x0 - 3 < (word[0] + word[2]) / 2 < area.x1 + 3
    ]
    words.sort(key=lambda word: word[1] + word[3])
    lines: list[list[tuple[float, float, float, float]]] = []
    for word in words:
        middle = (word[1] + word[3]) / 2
        if lines:
            first = lines[-1][0]
            if middle - (first[1] + first[3]) / 2 < (first[3] - first[1]) * 0.5:
                lines[-1].append(word)
                continue
        lines.append([word])

    rows: list[_Row] = []
    for line in lines:
        top, bottom = min(w[1] for w in line), max(w[3] for w in line)
        cells: list[Span] = []
        for x0, _, x1, _ in sorted(line):
            if cells and x0 - cells[-1][1] < (bottom - top) * 0.45:  # a word space
                cells[-1] = (cells[-1][0], max(cells[-1][1], x1))
            else:
                cells.append((x0, x1))
        rows.append(_Row(top, bottom, tuple(cells)))
    return rows


def _column_breaks(rows: Sequence[_Row], area: pymupdf.Rect) -> list[float]:
    """Where hardly any row has text; a few headings may span two columns."""
    allowed = len(rows) * 0.15
    breaks: list[float] = []
    start: int | None = None
    left = int(min((row.cells[0][0] for row in rows), default=area.x0)) + 1
    right = int(max((row.cells[-1][1] for row in rows), default=area.x1))
    for x in range(left, right + 1):
        covered = sum(any(a - 0.5 < x < b + 0.5 for a, b in row.cells) for row in rows)
        if covered <= allowed:
            start = x if start is None else start
        elif start is not None:
            if x - start >= 3:
                breaks.append((start + x - 1) / 2)
            start = None
    return breaks


def _draw_grid(
    page: pymupdf.Page, area: pymupdf.Rect, rows: list[_Row], columns: list[float]
) -> None:
    left = min(area.x0, min(row.cells[0][0] for row in rows) - 1)
    right = max(area.x1, max(row.cells[-1][1] for row in rows) + 1)
    middles = [(upper.bottom + lower.top) / 2 for upper, lower in zip(rows, rows[1:])]
    edges = [min(area.y0, rows[0].top), *middles, max(area.y1, rows[-1].bottom)]
    shape = page.new_shape()
    for y in edges:
        shape.draw_line((left, y), (right, y))
    for row, top, bottom in zip(rows, edges, edges[1:]):
        for x in (left, *columns, right):
            if not any(a < x < b for a, b in row.cells):
                shape.draw_line((x, top), (x, bottom))
    shape.finish(width=0.5)
    shape.commit()
