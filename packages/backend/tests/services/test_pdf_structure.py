"""Headings and tables found from how a paper is typeset, on small made-up PDFs."""

from collections.abc import Callable

import pymupdf
import pytest

from app.services.extractors import pymupdf4llm_extractor
from app.services.extractors.headings import find_headings
from app.services.extractors.pymupdf4llm_extractor import PyMuPdf4LlmExtractor, _tidy
from app.services.extractors.tables import complete_grids

PROSE = "This sentence is ordinary body text that fills most of the line it is on."


class Paper:
    """Writes lines of text down a page, like a very simple typesetter."""

    def __init__(self) -> None:
        self.document = pymupdf.open()
        self.new_page()

    def new_page(self) -> None:
        self.page = self.document.new_page()
        self.y = 72.0

    def line(
        self, text: str, *, size: float = 10, font: str = "helv", gap: float = 0
    ) -> None:
        self.y += size * 1.2 + gap
        self.page.insert_text((72, self.y), text, fontsize=size, fontname=font)

    def heading(self, text: str, *, size: float = 13, font: str = "hebo") -> None:
        self.line(text, size=size, font=font, gap=14)
        self.y += 6

    def prose(self, lines: int = 4) -> None:
        for _ in range(lines):
            self.line(PROSE)

    def found(self) -> list[tuple[int, str]]:
        return [(h.level, h.title) for h in find_headings(self.document)]


@pytest.fixture
def paper() -> Paper:
    return Paper()


def test_numbered_sections_with_their_levels(paper: Paper):
    paper.line("A Study of Something", size=18, font="hebo")
    paper.line("Some Author", font="hebo", gap=8)
    paper.heading("Abstract")
    paper.prose()
    for title in ("1 Introduction", "2 Method", "2.1 Setup", "2.2 Data", "3 Results"):
        paper.heading(title)
        paper.prose()
    paper.heading("References")

    # The title and the author stand out as well, but aren't sections.
    assert paper.found() == [
        (1, "Abstract"),
        (1, "1 Introduction"),
        (1, "2 Method"),
        (2, "2.1 Setup"),
        (2, "2.2 Data"),
        (1, "3 Results"),
        (1, "References"),
    ]


def test_numbered_sections_in_plain_body_type(paper: Paper):
    for title in ("1. Introduction", "2. Observations", "3. Model", "4. Discussion"):
        paper.heading(title, size=10, font="helv")
        paper.prose()
    assert [title for _, title in paper.found()] == [
        "1. Introduction",
        "2. Observations",
        "3. Model",
        "4. Discussion",
    ]


def test_numbered_references_are_not_sections(paper: Paper):
    for title in ("Introduction", "Methods", "Results"):
        paper.heading(title)
        paper.prose()
    paper.heading("References")
    for number in range(1, 9):
        paper.line(f"{number}. Smith J (2001) A paper about it", gap=8)
    assert [title for _, title in paper.found()] == [
        "Introduction",
        "Methods",
        "Results",
        "References",
    ]


def test_appendix_letters_follow_the_numbers(paper: Paper):
    for title in ("1 Introduction", "2 Method", "3 Results", "A Proofs", "A.1 Lemma"):
        paper.heading(title)
        paper.prose()
    paper.heading("B Extra experiments")
    paper.prose()
    assert paper.found()[3:] == [
        (1, "A Proofs"),
        (2, "A.1 Lemma"),
        (1, "B Extra experiments"),
    ]


def test_a_heading_over_two_lines_is_one_heading(paper: Paper):
    paper.heading("1 Introduction")
    paper.prose()
    paper.line("2 A comparison of the methods that", size=13, font="hebo", gap=14)
    paper.line("have been proposed so far", size=13, font="hebo")
    paper.y += 6
    paper.prose()
    paper.heading("3 Results")
    paper.prose()
    assert [title for _, title in paper.found()] == [
        "1 Introduction",
        "2 A comparison of the methods that have been proposed so far",
        "3 Results",
    ]


def test_headings_in_a_script_without_capitals(paper: Paper):
    for title in ("1 引言", "2 研究方法", "3 实验结果"):
        paper.heading(title, font="china-s")
        paper.prose()
    assert [title for _, title in paper.found()] == [
        "1 引言",
        "2 研究方法",
        "3 实验结果",
    ]


def test_the_outline_of_the_pdf_wins(paper: Paper):
    titles = ["Opening", "Middle part", "Details", "Closing"]
    for title in titles:
        paper.heading(title, size=10)
        paper.prose()
    levels = [1, 1, 2, 1]
    paper.document.set_toc([[n, t, 1] for n, t in zip(levels, titles, strict=True)])
    assert paper.found() == list(zip(levels, titles, strict=True))


def test_an_outline_that_does_not_match_the_text_is_ignored(paper: Paper):
    for title in ("1 Introduction", "2 Method", "3 Results"):
        paper.heading(title)
        paper.prose()
    paper.document.set_toc([[1, f"Section_{n}", 1] for n in range(1, 7)])
    assert [title for _, title in paper.found()] == [
        "1 Introduction",
        "2 Method",
        "3 Results",
    ]


@pytest.mark.parametrize(
    "write", [lambda p: None, lambda p: p.prose(1), lambda p: p.line("12", gap=20)]
)
def test_a_paper_without_headings(paper: Paper, write: Callable[[Paper], None]):
    write(paper)
    assert paper.found() == []


# --- tables -----------------------------------------------------------------

ROWS = [
    ("Model", "Accuracy", "F1"),
    ("Baseline", "71.2", "68.0"),
    ("Ours", "84.6", "82.3"),
    ("Ours, large", "86.7", "84.9"),
]


def _add_table(paper: Paper, *, caption: str | None = "Table 1: Results.") -> None:
    paper.y += 20
    rules = [paper.y]
    for index, row in enumerate(ROWS):
        paper.y += 14
        for x, cell in zip((76, 220, 340), row, strict=True):
            paper.page.insert_text((x, paper.y), cell, fontsize=10)
        if index == 0:
            rules.append(paper.y + 5)
    rules.append(paper.y + 5)
    for y in rules:
        paper.page.draw_line((72, y), (400, y), width=0.6)
    paper.y += 8
    if caption:
        paper.line(caption)
    paper.y += 10


def test_a_table_with_only_horizontal_rules_is_read_as_a_table(paper: Paper):
    paper.heading("1 Results")
    paper.prose()
    _add_table(paper)
    paper.prose()

    blocks = PyMuPdf4LlmExtractor().extract(paper.document.tobytes()).blocks

    (table,) = [block for block in blocks if block.block_type == "table"]
    rows = [
        tuple(cell.strip() for cell in line.strip("|").split("|"))
        for line in table.content.splitlines()
        if "---" not in line
    ]
    assert rows == ROWS


def test_rules_without_a_table_caption_are_left_alone(paper: Paper):
    _add_table(paper, caption=None)
    paper.y += 60
    paper.prose()
    assert complete_grids(paper.document) == 0


# --- the whole extractor ----------------------------------------------------


def test_extracts_sections_and_whole_paragraphs(paper: Paper):
    for title in ("1 Introduction", "2 Method", "2.1 Setup", "3 Results"):
        paper.heading(title)
        paper.prose(3)

    blocks = PyMuPdf4LlmExtractor().extract(paper.document.tobytes()).blocks

    paragraphs = [block for block in blocks if block.block_type == "paragraph"]
    assert [block.section_path for block in paragraphs] == [
        ["1 Introduction"],
        ["2 Method"],
        ["2 Method", "2.1 Setup"],
        ["3 Results"],
    ]
    assert paragraphs[0].content == " ".join([PROSE] * 3)


def test_a_paper_whose_structure_cannot_be_read_still_has_text(
    paper: Paper, monkeypatch: pytest.MonkeyPatch
):
    def fail(_: pymupdf.Document) -> None:
        raise RuntimeError("odd PDF")

    monkeypatch.setattr(pymupdf4llm_extractor, "find_headings", fail)
    paper.prose()
    (block,) = PyMuPdf4LlmExtractor().extract(paper.document.tobytes()).blocks
    assert PROSE in block.content


def test_tidy_removes_link_addresses_and_ligatures():
    text = "see [Smith (2020)](https://doi.org/10.1/x(2)y) for the ﬁrst ﬂow [3]"
    assert _tidy(text) == "see Smith (2020) for the first flow [3]"


def test_the_non_commercial_layout_model_is_not_installed():
    with pytest.raises(ImportError):
        import pymupdf.layout  # noqa: F401  # pyright: ignore[reportMissingImports]
