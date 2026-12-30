"""
Citation extraction service.

Pipeline:
1. extract_pdf_metadata() — read pypdf info dict / XMP for title, author, DOI etc.
2. extract_arxiv_id_from_text() — scan page 1 for an arXiv stamp
3. extract_doi_from_text() — regex scan first 3 pages for a DOI pattern
4. extract_title_from_layout() — font-size heuristic title extraction from page 1
5. lookup_doi_crossref() — fetch BibTeX + CSL-JSON from CrossRef via DOI
6. auto_extract_citation() — orchestrate the full pipeline and return a dict
"""

import json
import logging
import re
from io import BytesIO
from typing import Any, Optional

import httpx
import pymupdf
from pydantic import BaseModel
from pypdf import PdfReader

from app.core.external_fetch import fetch_external

logger = logging.getLogger(__name__)


# Exceptions


class CitationNotFoundError(Exception):
    """Raised when a citation (DOI/ISBN) is not found in external services."""

    pass


# Helpers

DOI_REGEX = re.compile(
    r"\b(10\.\d{4,9}/[-._;()/:A-Z0-9]{1,240})\b",
    re.IGNORECASE,
)

ARXIV_REGEX = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE)

_JUNK_TITLE = re.compile(
    r"\.(docx?|indd|dvi|tex|qxd)\b|^untitled$|^arXiv:\s*\d{4}\.\d{4,5}",
    re.I,
)


def _looks_like_junk_title(title: str) -> bool:
    """Return True for embedded titles that are clearly not real paper titles."""
    return bool(_JUNK_TITLE.search(title)) or len(title.split()) < 2


def _clean_doi_match(doi: str) -> str:
    """Strip trailing sentence punctuation greedily captured by DOI_REGEX.

    Strips ``.,;:`` unconditionally; strips a trailing ``)``/``]`` only when
    it is unbalanced within the match (so ``10.1000/foo(bar)`` is preserved).
    """
    doi = doi.rstrip(".,;:")
    while doi.endswith((")", "]")):
        if doi.endswith(")") and doi.count("(") < doi.count(")"):
            doi = doi[:-1].rstrip(".,;:")
        elif doi.endswith("]") and doi.count("[") < doi.count("]"):
            doi = doi[:-1].rstrip(".,;:")
        else:
            break
    return doi


def validate_doi(doi: str) -> str:
    """Validate DOI format.

    A valid DOI starts with 10. followed by 4-9 digits, then /, then any characters.
    See: https://www.doi.org/doi_handbook/2_Numbering.html#2.2

    Args:
        doi: DOI string

    Returns:
        The DOI string if valid

    Raises:
        ValueError: If DOI format is invalid
    """
    if not doi:
        raise ValueError("DOI cannot be empty")

    # Basic DOI format validation: 10.{4,9}/...
    doi_pattern = re.compile(r"^10\.\d{4,9}/[-._;()/:A-Z0-9]+$", re.IGNORECASE)
    if not doi_pattern.match(doi):
        raise ValueError(f"Invalid DOI format: {doi}")

    return doi


def validate_isbn(isbn: str) -> str:
    """Validate ISBN-10 or ISBN-13 format and checksum.

    Args:
        isbn: ISBN string, hyphens are allowed and will be stripped

    Returns:
        Cleaned ISBN string without hyphens

    Raises:
        ValueError: If ISBN format is invalid or checksum fails
    """
    # Strip hyphens and spaces, and convert x to X for consistency
    clean = isbn.replace("-", "").replace(" ", "").upper()

    # Check if it's valid format (digits only, or digits + X at end for ISBN-10)
    # X is valid ONLY as the check digit of an ISBN-10 (last char of a 10-char
    # string); ISBN-13 is digits only. A stray X elsewhere used to slip past
    # this guard and crash the ISBN-13 checksum loop with int("X").
    if clean.endswith("X"):
        if len(clean) != 10 or clean.count("X") != 1 or not clean[:9].isdigit():
            raise ValueError(f"Invalid ISBN format: {isbn}")
    elif not clean.isdigit():
        raise ValueError(f"Invalid ISBN format: {isbn}")

    # ISBN-10: 10 digits
    if len(clean) == 10:
        # Checksum: sum(digit * (10 - position)) mod 11 == 0
        # Check digit 'X' represents 10
        total = 0
        for i, char in enumerate(clean):
            if char == "X":
                digit = 10
            else:
                digit = int(char)
            total += digit * (10 - i)

        if total % 11 != 0:
            raise ValueError(f"Invalid ISBN checksum: {isbn}")
        return clean

    # ISBN-13: 13 digits
    if len(clean) == 13:
        # Checksum: sum(digit * (1 if position is odd else 3)) mod 10 == 0
        total = 0
        for i, char in enumerate(clean):
            digit = int(char)
            # Positions are 1-indexed for checksum calculation
            weight = 1 if (i + 1) % 2 == 1 else 3
            total += digit * weight

        if total % 10 != 0:
            raise ValueError(f"Invalid ISBN checksum: {isbn}")
        return clean

    raise ValueError(f"Invalid ISBN length: {isbn} (must be 10 or 13 digits)")


def extract_pdf_metadata(pdf_bytes: bytes) -> dict:
    """Read embedded metadata from a PDF using pypdf."""
    reader = PdfReader(BytesIO(pdf_bytes))
    meta = reader.metadata or {}

    def clean(value):
        return str(value).strip() if value else None

    title = clean(meta.get("/Title"))
    author = clean(meta.get("/Author"))
    doi = clean(meta.get("/DOI"))  # some producers embed DOI in XMP

    # Extract year from /Date, /Created, or /CreationDate
    year = None
    for key in ("/Date", "/Created", "/CreationDate"):
        raw = clean(meta.get(key))
        if raw:
            year_match = re.search(r"\b(19|20)\d{2}\b", raw)
            if year_match:
                year = int(year_match.group(0))
                break

    return {"title": title, "authors": author, "doi": doi, "year": year}


def extract_doi_from_text(pdf_bytes: bytes, max_pages: int = 3) -> Optional[str]:
    """Scan the first `max_pages` of the PDF text for a DOI pattern."""
    reader = PdfReader(BytesIO(pdf_bytes))
    for i, page in enumerate(reader.pages):
        if i >= max_pages:
            break
        text = page.extract_text() or ""
        match = DOI_REGEX.search(text)
        if match:
            return _clean_doi_match(match.group(1))
    return None


def extract_arxiv_id_from_text(pdf_bytes: bytes) -> Optional[str]:
    """Scan **page 1 only** for an arXiv identifier.

    Returns the bare id (e.g. ``2106.09685``) with any version suffix
    stripped, or ``None``. Page-1-only scoping avoids matching arXiv ids that
    appear in reference lists on later pages.
    """
    reader = PdfReader(BytesIO(pdf_bytes))
    if not reader.pages:
        return None
    text = reader.pages[0].extract_text() or ""
    match = ARXIV_REGEX.search(text)
    return match.group(1) if match else None


def extract_title_from_layout(pdf_bytes: bytes) -> Optional[str]:
    """Heuristically extract the paper title from page 1's font layout.

    Finds the largest-font text spans in the top 60% of page 1, joins
    same-size spans, and rejects junk (too short/long, filenames, etc.).
    Returns ``None`` when no confident candidate exists (e.g. scanned PDFs
    with no text layer), preserving the caller's existing fallback behavior.
    """
    try:
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
            if not len(doc):
                return None
            page = doc[0]
            page_height = page.rect.height
            spans = [
                (s["size"], s["text"].strip(), s["bbox"][1])
                for b in page.get_text("dict")["blocks"]
                if b.get("lines")
                for line in b["lines"]
                for s in line["spans"]
                if s["text"].strip()
            ]
    except Exception as exc:
        logger.debug("extract_title_from_layout failed: %s", exc)
        return None

    # Keep only spans in the top 60% of the page (titles sit near the top)
    spans = [s for s in spans if s[2] < page_height * 0.6]
    if not spans:
        return None

    max_size = max(s[0] for s in spans)
    title = " ".join(t for size, t, _ in spans if size >= max_size - 0.5)
    title = re.sub(r"\s+", " ", title).strip()

    if not (10 <= len(title) <= 300) or _looks_like_junk_title(title):
        return None
    return title


async def _ask_doi_service(url: str, headers: dict[str, str]) -> bytes:
    # A DOI redirects to wherever the one who registered it wants.
    return await fetch_external(url, max_bytes=5 * 1024**2, timeout=15, headers=headers)


async def lookup_doi_crossref(doi: str) -> dict[str, Any]:
    """
    Fetch metadata from CrossRef using content negotiation.

    Args:
        doi: DOI string to lookup

    Returns:
        dict with keys: doi, title, authors, year, bibtex, csl_json, source
        (isbn is always None for DOI lookups)

    Raises:
        ValueError: Invalid DOI format
        httpx.HTTPStatusError: DOI not found or API error
    """
    # Validate DOI format first
    validated_doi = validate_doi(doi)

    headers_bibtex = {"Accept": "application/x-bibtex"}
    headers_json = {"Accept": "application/vnd.citationstyles.csl+json"}
    url = f"https://doi.org/{validated_doi}"

    bibtex = (await _ask_doi_service(url, headers_bibtex)).decode(errors="replace")
    csl_json = json.loads(await _ask_doi_service(url, headers_json))
    try:
        title = csl_json.get("title")
        if isinstance(title, list):
            title = title[0] if title else None

        author_list = csl_json.get("author", [])
        authors = (
            ", ".join(
                f"{a.get('given', '')} {a.get('family', '')}".strip()
                for a in author_list
            )
            or None
        )

        issued = csl_json.get("issued", {})
        date_parts = issued.get("date-parts", [[]])
        year = date_parts[0][0] if date_parts and date_parts[0] else None
    except (AttributeError, LookupError, TypeError) as exc:
        raise ValueError(f"Unexpected answer about DOI {validated_doi}") from exc

    return {
        "doi": validated_doi,
        "isbn": None,
        "title": title,
        "authors": authors,
        "year": year,
        "bibtex": bibtex,
        "csl_json": csl_json,
        "source": "crossref",
    }


async def lookup_isbn_openlibrary(isbn: str) -> dict[str, Any]:
    """
    Fetch metadata from Open Library API by ISBN.

    Args:
        isbn: ISBN-10 or ISBN-13 string

    Returns:
        dict with keys: isbn, title, authors, year, bibtex, csl_json, source
        (doi is always None for ISBN lookups)

    Raises:
        ValueError: Invalid ISBN format
        CitationNotFoundError: ISBN not found in Open Library
        httpx.HTTPStatusError: API error (non-404 HTTP status)
    """
    # Validate ISBN first
    validated_isbn = validate_isbn(isbn)

    url = f"https://openlibrary.org/api/books?bibkeys=ISBN:{validated_isbn}&format=json&jscmd=data"

    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.get(url)
        response.raise_for_status()

        data = response.json()

        # Check if ISBN was found (empty dict = not found)
        key = f"ISBN:{validated_isbn}"
        if key not in data or not data[key]:
            raise CitationNotFoundError(f"ISBN not found: {validated_isbn}")

        book_data = data[key]

        # Extract fields
        title = book_data.get("title")
        authors_list = book_data.get("authors", [])
        authors = (
            ", ".join(a.get("name", "") for a in authors_list) if authors_list else None
        )

        # Parse year from publish_date
        year = None
        publish_date = book_data.get("publish_date", "")
        if publish_date:
            # Extract first 4-digit year (re module already imported at file top)
            year_match = re.search(r"\b(19|20)\d{2}\b", str(publish_date))
            if year_match:
                year = int(year_match.group(0))

        # Generate BibTeX as @book entry
        first_author_last = (
            authors_list[0].get("name", "").split()[-1] if authors_list else "unknown"
        )
        citation_key_base = re.sub(r"[^a-zA-Z0-9]", "", first_author_last)
        citation_key = f"{citation_key_base}{year}" if year else citation_key_base
        bibtex = f"@book{{{citation_key},\n"
        if title:
            bibtex += f"  title = {{{title}}},\n"
        if authors:
            bibtex += f"  author = {{{authors}}},\n"
        if year:
            bibtex += f"  year = {{{year}}},\n"
        publisher = (
            book_data.get("publishers", [{}])[0].get("name")
            if book_data.get("publishers")
            else None
        )
        if publisher:
            bibtex += f"  publisher = {{{publisher}}},\n"
        bibtex += f"  isbn = {{{validated_isbn}}},\n"
        bibtex += "}"

        # Build CSL-JSON like structure
        csl_json = {
            "type": "book",
            "title": title,
            "author": [{"name": a.get("name")} for a in authors_list]
            if authors_list
            else [],
            "issued": {"date-parts": [[year]]} if year else None,
            "publisher": publisher,
            "ISBN": validated_isbn,
        }

        return {
            "doi": None,
            "isbn": validated_isbn,
            "title": title,
            "authors": authors,
            "year": year,
            "bibtex": bibtex,
            "csl_json": csl_json,
            "source": "openlibrary",
        }


def _title_similarity(a: str, b: str) -> float:
    """Word-token Jaccard similarity between two titles (0.0 – 1.0).

    Normalizes by lowercasing and stripping non-alphanumeric chars before
    tokenizing on whitespace.
    """

    def normalize(s: str) -> list[str]:
        return re.sub(r"[^a-z0-9 ]", "", s.lower()).split()

    ta, tb = set(normalize(a)), set(normalize(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


async def search_semantic_scholar(
    title: str, authors: Optional[str] = None
) -> Optional[dict]:
    """
    Search Semantic Scholar for a paper by title.
    Returns a dict with doi, title, authors, year if a match is found, else None.
    Uses the /match endpoint which returns a single best result.
    """
    url = "https://api.semanticscholar.org/graph/v1/paper/search/match"
    params = {
        "query": title,
        "fields": "title,authors,year,externalIds,matchScore",
    }

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(url, params=params)
            if resp.status_code != 200:
                return None
            data = resp.json()

        items = data.get("data", [])
        if not items:
            return None

        paper = items[0]
        paper_title = paper.get("title", "")

        # Verify title similarity via word-token Jaccard (fuzzy match)
        if _title_similarity(paper_title, title) < 0.8:
            return None

        # Verify author overlap if we have local authors
        if authors:
            s2_authors = paper.get("authors", [])
            s2_names = {
                a.get("name", "").split()[-1].lower()
                for a in s2_authors
                if a.get("name")
            }
            local_names = {
                name.strip().split()[-1].lower()
                for name in authors.split(",")
                if name.strip()
            }
            if not (s2_names & local_names):
                return None

        ext_ids = paper.get("externalIds") or {}
        doi = ext_ids.get("DOI")
        arxiv_id = ext_ids.get("ArXiv")

        # If no DOI but has ArXiv ID, construct the arXiv DOI
        if not doi and arxiv_id:
            doi = f"10.48550/arXiv.{arxiv_id}"

        s2_authors_str = (
            ", ".join(a.get("name", "") for a in paper.get("authors", [])) or None
        )

        return {
            "doi": doi,
            "title": paper_title,
            "authors": s2_authors_str,
            "year": paper.get("year"),
        }
    except httpx.TimeoutException as exc:
        logger.warning("Semantic Scholar timeout for title '%s': %s", title, exc)
        return None
    except httpx.HTTPStatusError as exc:
        logger.debug(
            "Semantic Scholar returned HTTP %s for title '%s'",
            exc.response.status_code,
            title,
        )
        return None
    except (httpx.RequestError, KeyError, ValueError, IndexError) as exc:
        logger.warning(
            "Unexpected error searching Semantic Scholar for title '%s': %s",
            title,
            exc,
        )
        return None


class PdfHints(BaseModel):
    """What a PDF itself says about the paper in it."""

    title: Optional[str] = None
    authors: Optional[str] = None
    year: Optional[int] = None
    doi: Optional[str] = None
    page_count: Optional[int] = None
    first_page: str = ""


def read_hints(pdf_bytes: bytes, doi_hint: Optional[str] = None) -> PdfHints:
    """Read the title, authors, year and DOI out of a PDF, as far as it has them."""
    # Embedded metadata (fast)
    meta = extract_pdf_metadata(pdf_bytes)

    # Clean embedded title — reject obvious junk (filenames, "untitled", etc.)
    title = meta.get("title")
    if title and _looks_like_junk_title(title):
        title = None
    # Else a layout title candidate — font-size heuristic on page 1, which
    # rejects junk itself
    title = title or extract_title_from_layout(pdf_bytes)

    # Determine DOI — prefer hint, then embedded, then arXiv scan, then text scan.
    # Uses walrus assignment so arXiv/text scans are only run when earlier
    # candidates are falsy.
    doi = (
        doi_hint
        or meta.get("doi")
        or (
            f"10.48550/arXiv.{aid}"
            if (aid := extract_arxiv_id_from_text(pdf_bytes))
            else None
        )
        or extract_doi_from_text(pdf_bytes)
    )
    # Normalize: strip URL prefixes like https://doi.org/ and trailing punctuation
    if doi:
        doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi)
        doi = _clean_doi_match(doi[:2000])
    return PdfHints(
        title=_tidy(title, 1000),
        authors=_tidy(meta.get("authors"), 20_000),
        year=meta.get("year"),
        doi=doi if doi and len(doi) <= 255 else None,
    )


def _tidy(value: Optional[str], length: int) -> Optional[str]:
    """Without control characters, which the database refuses, and not too long."""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", value or "")[:length].strip() or None


def needs_password(pdf_bytes: bytes) -> bool:
    """Whether a PDF can't be opened without a password."""
    try:
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as document:
            return bool(document.needs_pass)
    except (RuntimeError, ValueError):
        return False  # broken, which reading it will tell


def read_hints_and_length(pdf_bytes: bytes) -> PdfHints:
    """The same, with the number of pages and the text of the first one."""
    reader = PdfReader(BytesIO(pdf_bytes))
    hints = read_hints(pdf_bytes)
    hints.page_count = len(reader.pages)
    if reader.pages:
        hints.first_page = (reader.pages[0].extract_text() or "")[:20_000]
    return hints


def find_doi(text: str) -> Optional[str]:
    """The DOI in a link or a piece of text."""
    match = DOI_REGEX.search(text)
    return _clean_doi_match(match.group(1)) if match else None


async def auto_extract_citation(
    pdf_bytes: bytes, doi_hint: Optional[str] = None
) -> dict:
    """
    Full pipeline: try to find a DOI, fall back to embedded metadata,
    then look up CrossRef and return a complete citation dict.
    """
    return await look_up(read_hints(pdf_bytes, doi_hint))


async def look_up(hints: PdfHints) -> dict[str, Any]:
    """Complete what a PDF says about itself with what publishers know."""
    meta = {"authors": hints.authors, "year": hints.year}
    title_candidate = hints.title
    doi = hints.doi

    if doi:
        try:
            crossref = await lookup_doi_crossref(doi)
            return {
                "doi": doi,
                "title": crossref.get("title") or title_candidate,
                "authors": crossref.get("authors") or meta.get("authors"),
                "year": crossref.get("year") or meta.get("year"),
                "bibtex": crossref.get("bibtex") or _generate_minimal_bibtex(doi),
                "csl_json": crossref.get("csl_json"),
                "source": "crossref",
            }
        except ValueError as exc:
            logger.debug("DOI validation failed for DOI '%s': %s", doi, exc)
            # Fall through to next strategy
        except httpx.RequestError as exc:
            logger.warning("CrossRef not reached for DOI '%s': %s", doi, exc)
            # Fall through to next strategy
        except httpx.HTTPStatusError as exc:
            logger.debug(
                "CrossRef lookup failed for DOI '%s': HTTP %s",
                doi,
                exc.response.status_code,
            )
            # Fall through to next strategy

    # No DOI — try Semantic Scholar title search
    if title_candidate:
        s2_result = await search_semantic_scholar(title_candidate, meta.get("authors"))
        if s2_result:
            s2_doi = s2_result.get("doi")
            # Try CrossRef with the discovered DOI for BibTeX
            if s2_doi:
                try:
                    crossref = await lookup_doi_crossref(s2_doi)
                    return {
                        "doi": s2_doi,
                        "title": crossref.get("title")
                        or s2_result.get("title")
                        or title_candidate,
                        "authors": crossref.get("authors")
                        or s2_result.get("authors")
                        or meta.get("authors"),
                        "year": crossref.get("year")
                        or s2_result.get("year")
                        or meta.get("year"),
                        "bibtex": crossref.get("bibtex")
                        or _generate_minimal_bibtex(s2_doi),
                        "csl_json": crossref.get("csl_json"),
                        "source": "semantic_scholar+crossref",
                    }
                except ValueError as exc:
                    logger.debug(
                        "DOI validation failed for S2 DOI '%s': %s",
                        s2_doi,
                        exc,
                    )
                except httpx.RequestError as exc:
                    logger.warning(
                        "CrossRef not reached for S2 DOI '%s': %s", s2_doi, exc
                    )
                except httpx.HTTPStatusError as exc:
                    logger.debug(
                        "CrossRef lookup failed for S2 DOI '%s': HTTP %s",
                        s2_doi,
                        exc.response.status_code,
                    )
                # CrossRef lookup failed, use S2 data directly

            # Return Semantic Scholar data with generated BibTeX
            s2_title = s2_result.get("title") or title_candidate or "Unknown Title"
            s2_authors = (
                s2_result.get("authors") or meta.get("authors") or "Unknown Author"
            )
            s2_year = s2_result.get("year") or meta.get("year")
            return {
                "doi": s2_doi,
                "title": s2_title,
                "authors": s2_authors,
                "year": s2_year,
                "bibtex": _generate_minimal_bibtex_from_meta(
                    s2_title, s2_authors, s2_year
                ),
                "csl_json": None,
                "source": "semantic_scholar",
            }

    # No DOI, no S2 match — build citation from metadata/layout only.
    # Preserve any DOI that was found via arXiv/text scan even when CrossRef
    # and S2 both failed, so downstream features (e.g. OpenAlex recommendations)
    # can still use it.
    title = title_candidate or "Unknown Title"
    authors = meta.get("authors") or "Unknown Author"
    year = meta.get("year")
    bibtex = _generate_minimal_bibtex_from_meta(title, authors, year)
    return {
        "doi": doi,
        "title": title,
        "authors": authors,
        "year": year,
        "bibtex": bibtex,
        "csl_json": None,
        "source": "auto",
    }


# BibTeX helpers


def _generate_minimal_bibtex(doi: str) -> str:
    """Fallback BibTeX when CrossRef is unreachable."""
    key = re.sub(r"[^a-zA-Z0-9]", "", doi)[:16]
    return f"@misc{{{key},\n  doi = {{{doi}}},\n}}"


def _generate_minimal_bibtex_from_meta(
    title: str, authors: str, year: Optional[int] = None
) -> str:
    """Construct a skeleton BibTeX entry from embedded PDF metadata."""
    return build_bibtex(title, authors, year, None)


def build_bibtex(
    title: Optional[str],
    authors: Optional[str],
    year: Optional[int],
    doi: Optional[str],
) -> str:
    """Build a clean skeleton BibTeX entry from citation fields.

    Used when nobody has a better one, and when the user edits the fields without
    touching bibtex, so that what export emits stays in sync with them.
    """
    first_author = (authors or "").split(",")[0].split()
    key = re.sub(r"[^a-zA-Z0-9]", "", first_author[-1] if first_author else "unknown")
    if year:
        key = f"{key}{year}"
    entry = f"@article{{{key},\n"
    if title:
        entry += f"  title  = {{{title}}},\n"
    if authors:
        entry += f"  author = {{{authors}}},\n"
    if year:
        entry += f"  year   = {{{year}}},\n"
    if doi:
        entry += f"  doi    = {{{doi}}},\n"
    entry += "}"
    return entry
