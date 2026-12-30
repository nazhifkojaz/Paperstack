"""Turning what publishers and PDFs say about a paper into something to show."""

import html
import re
import unicodedata
from collections.abc import Sequence
from pathlib import PurePosixPath

# What older citations say when nothing was found.
_NOBODY = {"", "unknown author", "unknown"}


def plain_text(value: str) -> str:
    """Without the HTML that Crossref puts in titles and abstracts."""
    return " ".join(html.unescape(re.sub(r"<[^<>]+>", " ", value)).split())


def placeholder_title(filename: str) -> str:
    """The title of a paper until we know its real one: the name of its file."""
    name = PurePosixPath(filename).name
    # Every stored name starts with a random id, to keep it unique.
    name = re.sub(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}_", "", name)
    name = re.sub(r"\.pdf$", "", name, flags=re.IGNORECASE)
    return " ".join(name.replace("_", " ").split())[:500] or "Untitled"


def family_names(authors: str | None) -> list[str]:
    """The family names in "Ada Lovelace, Alan Turing" or "Lovelace, A.; Turing, A."."""
    if authors is None or authors.strip().lower() in _NOBODY:
        return []
    if ";" in authors:
        people = [person.split(",")[0] for person in authors.split(";")]
        return [name for person in people if (name := person.strip())]
    people = re.split(r",|\band\b", authors)
    return [words[-1] for person in people if (words := person.split())]


def cite_key(names: Sequence[str], year: int | None) -> str | None:
    """A short name for a paper, such as "lewis2020"."""
    if not names:
        return None
    letters = unicodedata.normalize("NFKD", names[0]).lower()
    key = "".join(c for c in letters if c.isalnum())
    return f"{key[:24]}{year or ''}" or None


def with_key(entry: str, key: str | None, used: set[str]) -> str:
    """A BibTeX entry under this key, or under its own without one. LaTeX refuses a
    file that has a key twice, so the second one gets a letter, as in "lee2020b"."""
    start = re.match(r"(@\w+\s*\{)([^,\s{}]*)", entry)
    if start is None:
        return entry
    wanted = key or start[2] or "unknown"
    letters = ("", *"bcdefghijklmnopqrstuvwxyz")
    free = (name for x in letters if (name := wanted + x) not in used)
    name = next(free, f"{wanted}-{len(used)}")
    used.add(name)
    return start[1] + name + entry[start.end() :]


def readable(markdown: str) -> str:
    """Text from a PDF as someone reads it, without the marks for bold and tables."""
    text = re.sub(r"<br\s*/?>", " ", markdown)
    text = re.sub(r"\*\*|~~|`", "", text)
    text = "\n".join(_cells(line) for line in text.split("\n"))
    # Italics, but not the lines inside a word_like_this.
    return re.sub(r"(?<![^\W_])_+|_+(?![^\W_])", "", text)


def _cells(line: str) -> str:
    """One row of a table. A single bar can be a formula, such as p(y|x)."""
    row = line.strip()
    if not (row.startswith("|") or row.endswith("|") or row.count("|") > 2):
        return line
    return " ".join(cell for cell in row.split("|") if cell.strip(" -:"))


def mentions(page: str, title: str) -> bool:
    """Whether a page says this title, however its text was broken up."""
    text = _letters(page)
    words = [w for word in title.split() if len(w := _letters(word)) > 3]
    if not words:
        return _letters(title) in text
    return sum(word in text for word in words) >= 0.7 * len(words)


def _letters(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value).lower()
    return "".join(c for c in folded if c.isalnum())
