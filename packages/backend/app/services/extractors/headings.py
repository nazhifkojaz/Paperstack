"""Find the section headings of a paper.

The PDF's own outline is used when it has one that matches the text. Otherwise
headings are recognised by how papers are typeset: they stand on lines of their
own, with numbers that count up through the paper, or in a style that also
carries the section names every paper has ("Methods", "References").
"""

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from statistics import median
from typing import Any, cast

import pymupdf

Box = tuple[float, float, float, float]

_SECTION_NAMES = re.compile(
    r"(abstract|summary|introduction|background|preliminaries|related works?"
    r"|(materials and |data and )?methods?|methodology|experiments?"
    r"|(experimental |main )?results( and discussion)?|evaluation|discussion"
    r"|(discussion and )?conclusions?( and .{3,30})?|limitations|future work"
    r"|acknowledge?ments?|(list of )?references( and notes)?|bibliography|literature cited"
    r"|(supplementary|supporting) (material|information)|appendix|appendices)",
    re.IGNORECASE,
)
_REFERENCES = re.compile(
    r"(\d+\.?\s+)?((list of )?references( and notes)?|bibliography|literature cited)",
    re.IGNORECASE,
)
# "3", "3.1", "3.1.2.", "IV.", "A", "A.1", "Appendix B"
_NUMBER = re.compile(
    r"(?:(?P<arabic>\d{1,2}(?:\.\d{1,2}){0,3})|(?P<roman>[IVX]{1,5})(?=\.)"
    r"|(?:Appendix )?(?P<letter>[A-Z](?:\.\d{1,2}){0,3}))"
    r"(?:[.:)]\s*|\s+)(?=\S)"
)
_CAPTION = re.compile(
    r"(fig(ure|\.)?|tab(le|\.)?|algorithm|listing|box|scheme|movie|video)\s*[\dIVXS]",
    re.IGNORECASE,
)
# "2.1 Setup . . . . . 7"
_CONTENTS_ENTRY = re.compile(r"(\.\s*){3,}\d*$|\s\d{1,3}$")
_ROMAN = {
    numeral: value
    for value, numeral in enumerate(
        "I II III IV V VI VII VIII IX X XI XII XIII XIV XV".split(), start=1
    )
}
_MAX_CHARS = 160
_MAX_WORDS = 22


@dataclass(frozen=True, slots=True)
class Heading:
    page: int  # 0-based
    boxes: tuple[Box, ...]  # one for each line it runs over
    title: str
    level: int


@dataclass(frozen=True, slots=True)
class _Style:
    size: float
    bold: bool
    italic: bool
    caps: bool


@dataclass(slots=True)
class _Line:
    page: int
    text: str
    box: Box
    style: _Style
    share: float  # how much of it is in that style; the rest is often math
    gap: float  # white space above it, in line heights
    alone: bool = True  # not the start of a paragraph that goes on below
    leads_in: bool = False  # has body text below it


def find_headings(document: pymupdf.Document) -> list[Heading]:
    lines = _read_lines(document)
    if not lines:
        return []
    return _from_outline(document, lines) or _from_typography(lines)


# --- reading the lines ------------------------------------------------------


def _read_lines(document: pymupdf.Document) -> list[_Line]:
    lines: list[_Line] = []
    for number in range(document.page_count):
        page = document.load_page(number)
        content = cast(
            dict[str, Any], page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
        )
        previous: _Line | None = None
        for block in content["blocks"]:
            for spans in _rows(block.get("lines", [])):
                line = _make_line(number, spans, previous)
                if line is not None:
                    if previous is not None and 0 <= line.gap < 0.4:
                        previous.alone = _width(previous) < _width(line) * 0.75
                    lines.append(line)
                    previous = line
    return lines


def _rows(lines: list[dict[str, Any]]) -> Iterator[list[dict[str, Any]]]:
    """Join pieces on one baseline: a heading's number is often a piece of its own."""
    row: list[dict[str, Any]] = []
    for line in lines:
        if abs(line["dir"][1]) > 0.01:  # not horizontal
            continue
        spans = [span for span in line["spans"] if span["text"].strip()]
        if not spans:
            continue
        if row:
            last, first = row[-1]["bbox"], spans[0]["bbox"]
            height = last[3] - last[1]
            same_line = abs(first[3] - last[3]) < height * 0.4
            if same_line and -2 < first[0] - last[2] < height * 4:
                row.extend(spans)
                continue
            yield row
        row = spans
    if row:
        yield row


def _width(line: _Line) -> float:
    return line.box[2] - line.box[0]


def _make_line(
    page: int, spans: list[dict[str, Any]], previous: _Line | None
) -> _Line | None:
    text = ""
    right = None
    for span in spans:
        # Small caps come as separate pieces ("I" + "NTRODUCTION"): only a real
        # gap between pieces is a space.
        if right is not None and span["bbox"][0] - right > span["size"] * 0.15:
            text += " "
        text += span["text"]
        right = span["bbox"][2]
    text = " ".join(text.split())
    if not text:
        return None

    weights: Counter[tuple[bool, bool]] = Counter()
    letters = 0
    for span in spans:
        count = sum(character.isalpha() for character in span["text"])
        weights[_is_bold(span), bool(span["flags"] & 2)] += count
        letters += count
    (bold, italic), most = max(weights.items(), key=lambda item: item[1])
    # Small caps mix two sizes of one font. A bullet has a font of its own.
    font = max(spans, key=lambda span: len(span["text"]))["font"]
    sizes = [span["size"] for span in spans if span["font"] == font]
    words = _NUMBER.sub("", text, count=1)
    style = _Style(
        size=round(max(sizes) * 2) / 2,
        bold=bold,
        italic=italic,
        caps=_is_capitals(words),
    )
    box: Box = (
        min(span["bbox"][0] for span in spans),
        min(span["bbox"][1] for span in spans),
        max(span["bbox"][2] for span in spans),
        max(span["bbox"][3] for span in spans),
    )
    height = max(box[3] - box[1], 1.0)
    # Above the previous line means a new column, which starts with a gap.
    above = (box[1] - previous.box[3]) / height if previous else 9.0
    return _Line(
        page=page,
        text=text,
        box=box,
        style=style,
        share=most / letters if letters else 0.0,
        gap=above if above > -0.8 else 9.0,
    )


def _is_capitals(text: str) -> bool:
    letters = [character for character in text if character.isalpha()]
    capitals = sum(letter.isupper() for letter in letters)
    return len(letters) > 1 and capitals >= len(letters) * 0.85


def _is_bold(span: dict[str, Any]) -> bool:
    name = span["font"].lower()
    return bool(span["flags"] & 16) or any(
        word in name for word in ("bold", "black", "heavy", "medi", "cmbx", "semibold")
    )


# --- the PDF's own outline --------------------------------------------------


def _from_outline(document: pymupdf.Document, lines: list[_Line]) -> list[Heading]:
    """Outline entries that appear as a line of text on the page they point to."""
    outline = cast(list[tuple[int, str, int]], document.get_toc())
    entries = [(level, title, page - 1) for level, title, page in outline if title]
    if len(entries) < 4:
        return []
    by_page: defaultdict[int, list[int]] = defaultdict(list)
    for index, line in enumerate(lines):
        by_page[line.page].append(index)

    headings: list[Heading] = []
    used: set[int] = set()
    for level, title, page in entries:
        wanted = _letters(title)
        if len(wanted) < 3:
            continue
        # Some outlines point at the end of the page before.
        for candidate_page in (page, page + 1):
            match = _match_lines(wanted, by_page[candidate_page], lines, used)
            if match:
                used.update(match)
                headings.append(
                    Heading(
                        page=candidate_page,
                        boxes=tuple(lines[i].box for i in match),
                        title=" ".join(lines[i].text for i in match),
                        level=min(level, 6),
                    )
                )
                break
    # Made-up entries ("Section_1") don't match any text.
    if len(headings) < max(4, len(entries) * 0.6):
        return []
    return sorted(headings, key=_position)


def _match_lines(
    wanted: str, page_lines: list[int], lines: list[_Line], used: set[int]
) -> list[int]:
    """The one to three consecutive lines that together spell an outline title."""
    for start, first in enumerate(page_lines):
        if first in used:
            continue
        found = ""
        for count in range(3):
            if start + count >= len(page_lines):
                break
            found += _letters(lines[page_lines[start + count]].text)
            if found == wanted:
                return page_lines[start : start + count + 1]
            if not wanted.startswith(found):
                break
    return []


def _letters(text: str) -> str:
    """A title without its number, for comparing: spaces and accents vary."""
    plain = unicodedata.normalize("NFKC", text).strip()  # "ﬁ" is one character
    return re.sub(r"[\W\d_]+", "", _NUMBER.sub("", plain, count=1)).lower()


# --- typography -------------------------------------------------------------


def _from_typography(lines: list[_Line]) -> list[Heading]:
    body = _body_style(lines)
    _mark_lead_ins(lines, body)
    skipped = _running_headers(lines) | _contents_entries(lines)
    possible = [
        line for line in lines if line.text not in skipped and _reads_like_one(line)
    ]
    levels = _numbered_sections(possible, body)
    if levels:
        levels |= _unnumbered_among(possible, levels, body)
    else:
        levels = _by_style(possible, body, pages=lines[-1].page + 1)
    return _join_lines(_without_front_matter(levels, lines), lines)


def _body_style(lines: list[_Line]) -> _Style:
    characters: Counter[_Style] = Counter()
    for line in lines:
        characters[line.style] += len(line.text)
    return characters.most_common(1)[0][0]


def _running_headers(lines: list[_Line]) -> set[str]:
    """Texts printed on many pages, such as the paper's title above each one."""
    pages: defaultdict[str, set[int]] = defaultdict(set)
    for line in lines:
        pages[line.text].add(line.page)
    return {text for text, found in pages.items() if len(found) >= 3}


def _contents_entries(lines: list[_Line]) -> set[str]:
    """Lines of a table of contents: numbered, and ending in a page number."""
    pages: defaultdict[int, set[str]] = defaultdict(set)
    for line in lines:
        if _CONTENTS_ENTRY.search(line.text) and _NUMBER.match(line.text):
            pages[line.page].add(line.text)
    return {text for found in pages.values() if len(found) >= 6 for text in found}


def _reads_like_one(line: _Line) -> bool:
    text = line.text
    if len(text) > _MAX_CHARS or len(text.split()) > _MAX_WORDS:
        return False
    number = _NUMBER.match(text)
    letters = sum(character.isalpha() for character in text)
    if letters < (2 if number else 3) or _CAPTION.match(text):
        return False
    if line.share < (0.6 if number else 0.9):
        return False
    first = text[number.end() :][:1] if number else text[:1]
    # Not "is upper case": Chinese, Arabic and others have no such thing.
    starts_well = first.isalnum() and not first.islower()
    return starts_well and text[-1] not in (",;=" if number else ",;=.")


def _stands_out(style: _Style, body: _Style) -> bool:
    return style.size >= body.size - 1 and (
        style.size >= body.size + 0.5
        or (style.bold and not body.bold)
        or (style.caps and not body.caps)
        or (style.italic and not body.italic)
    )


def _is_section_name(text: str) -> bool:
    title = _NUMBER.sub("", text, count=1).strip(" .:")
    return _SECTION_NAMES.fullmatch(title) is not None


# Numbers are the best sign: "2", "2.1", "2.2", "3" in that order through the
# paper. Tables and lists have numbers too, but theirs don't fit in the run.

_Key = tuple[int, ...]
_LETTERS = 100  # appendix "A" sorts after every numbered section


@dataclass(frozen=True, slots=True)
class _Step:
    score: float
    count: int
    line: _Line
    key: _Key
    before: "_Step | None"


def _numbered_sections(possible: list[_Line], body: _Style) -> dict[int, int]:
    """The longest run of section numbers, as ``{id(line): level}``."""
    arabic = _longest_run(possible, body, _arabic_key)
    roman = _longest_run(possible, body, _roman_key)
    if roman is not None and (arabic is None or roman.score >= arabic.score):
        levels = _levels_of(roman)
        # Under "II." come "A." and then "1.".
        for line in possible:
            number = _NUMBER.match(line.text)
            if id(line) in levels or not number or not _stands_out(line.style, body):
                continue
            if number.group().strip()[-1] in ".)" and len(number.group().strip()) == 2:
                levels[id(line)] = 3 if number["arabic"] else 2
        return levels
    return _levels_of(arabic) if arabic is not None else {}


def _levels_of(last: _Step) -> dict[int, int]:
    levels: dict[int, int] = {}
    step: _Step | None = last
    while step is not None:
        levels[id(step.line)] = len(step.key)
        step = step.before
    return levels


def _longest_run(
    possible: list[_Line], body: _Style, key_of: Callable[[str], _Key | None]
) -> _Step | None:
    numbered: list[tuple[int, _Key, _Line]] = []
    in_references = False
    for line in possible:
        key = key_of(line.text)
        if key is not None and not (in_references and key[0] < _LETTERS):
            numbered.append((line.page, key, line))
        in_references = in_references or _REFERENCES.fullmatch(line.text) is not None
    # Two columns aren't always stored in reading order, so a page is sorted.
    numbered.sort(key=lambda item: item[:2])

    ends: dict[_Key, _Step] = {}  # the best run ending in each number
    for _, key, line in numbered:
        if _stands_out(line.style, body):
            weight = 1.0
        elif (
            line.gap >= 0.4
            and line.text[-1] != "."
            and line.alone
            and (key[0] < _LETTERS or len(key) > 1)
        ):
            weight = 0.5
        else:
            continue
        best = _Step(weight if key == (1,) else weight / 4, 1, line, key, None)
        for end in ends.values():
            if end.score + weight <= best.score:
                continue
            score = end.score + weight * _follows(end.key, key)
            if score > end.score and score > best.score:
                best = _Step(score, end.count + 1, line, key, end)
        if key not in ends or best.score > ends[key].score:
            ends[key] = best
    # A lone "A ..." at the end is more likely a word than an appendix.
    runs = [
        end
        for end in ends.values()
        if end.count >= 3 and end.score >= 2 and not _is_bare_a(end.line.text)
    ]
    return max(runs, key=lambda run: run.score, default=None)


def _follows(before: _Key, key: _Key) -> float:
    """1 if the number comes right after the other, less if some were missed."""
    if not before < key:
        return 0
    depth = len(key)
    if key[0] > _LETTERS and before[0] < _LETTERS:
        return {_LETTERS + 1: 1.0, _LETTERS + 2: 0.5}.get(key[0], 0) / depth
    if key[:-1] == before[: depth - 1] and len(before) >= depth - 1:
        previous = before[depth - 1] if len(before) >= depth else 0
        if key[-1] - previous <= 2:
            return 1.0 if key[-1] - previous == 1 else 0.5
    return 0.1 if key[0] - before[0] <= 2 and max(key[1:], default=1) <= 3 else 0


def _arabic_key(text: str) -> _Key | None:
    match = _NUMBER.match(text)
    if match is None:
        return None
    if match["arabic"]:
        return tuple(int(part) for part in match["arabic"].split("."))
    letter = match["letter"] or match["roman"]
    if len(letter.split(".")[0]) > 1:
        return None
    first, *rest = letter.split(".")
    return (_LETTERS + ord(first) - 64, *(int(part) for part in rest))


def _roman_key(text: str) -> _Key | None:
    match = _NUMBER.match(text)
    if match is None or not match["roman"]:
        return None
    number = _ROMAN.get(match["roman"])
    return (number,) if number else None


def _is_bare_a(text: str) -> bool:
    return re.match(r"A\s+(?!appendi|suppl)", text, re.IGNORECASE) is not None


def _unnumbered_among(
    possible: list[_Line], numbered: dict[int, int], body: _Style
) -> dict[int, int]:
    """Such as "Abstract" and "References", in a paper with numbered sections."""
    styles: defaultdict[_Style, list[int]] = defaultdict(list)
    for line in possible:
        if id(line) in numbered:
            styles[line.style].append(numbered[id(line)])
    found: dict[int, int] = {}
    members: defaultdict[_Style, list[_Line]] = defaultdict(list)
    started = False
    for line in possible:
        if id(line) in numbered:
            started = True
        elif _REFERENCES.fullmatch(line.text) and line.gap >= 0.6:
            found[id(line)] = 1
        elif not _stands_out(line.style, body):
            continue
        elif _is_section_name(line.text):
            found[id(line)] = 1
        elif started and line.style.size > body.size and line.style in styles:
            found[id(line)] = min(styles[line.style])
        elif started and line.style not in styles:
            members[line.style].append(line)
    # Unnumbered headings below the numbered ones.
    deepest = max(numbered.values())
    for style, those in members.items():
        if 2 <= len(those) <= possible[-1].page * 3 and _set_apart(style, those, body):
            found |= {id(line): min(deepest + 1, 6) for line in those if line.leads_in}
    return found


def _by_style(possible: list[_Line], body: _Style, pages: int) -> dict[int, int]:
    """Without numbers: styles that "Methods" or "Results" also have."""
    members: defaultdict[_Style, list[_Line]] = defaultdict(list)
    for line in possible:
        if _stands_out(line.style, body) and (
            line.gap >= 0.15 or line.style.size > body.size
        ):
            members[line.style].append(line)

    named = [
        style
        for style, found in members.items()
        if any(_is_section_name(line.text) for line in found)
    ]
    accepted = {
        style
        for style, found in members.items()
        if style in named
        or (2 <= len(found) <= pages * 3 and _set_apart(style, found, body))
    }
    # The style of "Introduction" is level 1, less prominent ones come below.
    top = max(map(_prominence, named), default=None)
    ranks = sorted({_prominence(style) for style in accepted}, reverse=True)
    below = [rank for rank in ranks if top is None or rank < top]
    return {
        id(line): 1
        if top is not None and _prominence(style) >= top
        else min(below.index(_prominence(style)) + (1 if top is None else 2), 6)
        for style in accepted
        for line in members[style]
    }


def _set_apart(style: _Style, found: list[_Line], body: _Style) -> bool:
    """Larger than the text, or with white space above and text below, unlike
    the labels in tables and figures."""
    if sum(line.leads_in for line in found) < len(found) * 0.6:
        return False
    return style.size >= body.size + 1 or (
        median(line.gap for line in found) >= 1
        and len({line.page for line in found}) >= 2
    )


def _mark_lead_ins(lines: list[_Line], body: _Style) -> None:
    """Note which lines have a full line of body text below them."""
    widths = [_width(line) for line in lines if line.style == body]
    enough = median(widths) * 0.6
    for index, line in enumerate(lines):
        below = lines[index + 1 : index + 4]
        after = next((other for other in below if other.style != line.style), None)
        line.leads_in = (
            after is not None
            and after.page - line.page in (0, 1)
            and after.style == body
            and _width(after) >= enough
        )


def _prominence(style: _Style) -> tuple[float, bool, bool, bool]:
    return style.size, style.bold, style.caps, not style.italic


def _without_front_matter(levels: dict[int, int], lines: list[_Line]) -> dict[int, int]:
    """Drop the title and the authors: what comes before the first real section."""
    first_page = [line for line in lines if line.page == 0 and id(line) in levels]
    for index, line in enumerate(first_page):
        if _is_section_name(line.text) or _depth(line.text):
            before = {id(line) for line in first_page[:index]}
            return {key: level for key, level in levels.items() if key not in before}
    return levels


def _depth(text: str) -> int:
    key = _arabic_key(text)
    return 0 if key is None or _is_bare_a(text) else len(key)


def _join_lines(levels: dict[int, int], lines: list[_Line]) -> list[Heading]:
    """Build the headings, adding second lines to the ones they belong to."""
    body = _body_style(lines)
    headings: list[Heading] = []
    previous: _Line | None = None  # the last line of the heading before
    for line in lines:
        level = levels.get(id(line))
        if (
            previous is not None
            and _stands_out(line.style, body)
            and _continues(previous, line)
        ):
            last = headings.pop()
            title = (
                last.title[:-1] + line.text
                if last.title.endswith("-")
                else f"{last.title} {line.text}"
            )
            headings.append(
                Heading(last.page, (*last.boxes, line.box), title, last.level)
            )
            previous = line
        elif level is not None:
            headings.append(Heading(line.page, (line.box,), line.text, level))
            previous = line
        else:
            previous = None
    return headings


def _continues(previous: _Line, line: _Line) -> bool:
    return (
        line.page == previous.page
        and line.style == previous.style
        and line.share >= 0.65
        and line.gap < 0.6
        and 0 < line.box[1] - previous.box[1] < (line.box[3] - line.box[1]) * 2
        and not _depth(line.text)
        and not _is_section_name(line.text)
        and not _is_section_name(previous.text)
    )


def _position(heading: Heading) -> tuple[int, float]:
    return heading.page, heading.boxes[0][1]
