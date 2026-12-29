"""Tests for the OpenAlex client (C2 related-work recommender)."""

import uuid

import pytest
import respx
from httpx import Response

from app.services.openalex_client import (
    _OPENALEX_NOT_FOUND,
    OpenAlexWork,
    _parse_work,
    fetch_works_by_dois,
    fetch_works_batch,
    find_copies,
    is_same_work,
    normalize_doi,
    select_backfill_targets,
)

_BASE_URL = "https://api.openalex.org"


class TestCopies:
    @pytest.mark.parametrize(
        ("title", "year", "expected"),
        [
            ("Adam: A Method for Stochastic Optimization", 2014, True),
            ("ADAM - a method for stochastic optimization.", None, True),
            ("Adam: A Method for Convex Optimization", 2015, False),
            ("", 2015, False),
            (None, 2015, False),
        ],
    )
    def test_the_title_decides(self, title, year, expected):
        work = OpenAlexWork(
            "W1", title="Adam: A Method for Stochastic Optimization", year=2015
        )
        assert is_same_work(work, title, year) is expected

    @pytest.mark.parametrize(
        ("year", "expected"), [(1999, True), (2012, False), (None, False)]
    )
    def test_with_a_short_title_the_year_has_to_fit(self, year, expected):
        work = OpenAlexWork("W1", title="Random Forests", year=2001)
        assert is_same_work(work, "Random forests", year) is expected

    @respx.mock
    async def test_looks_up_what_is_cited_most_in_batches(self):
        route = respx.get(f"{_BASE_URL}/works").mock(
            side_effect=[
                Response(
                    200,
                    json={
                        "results": [
                            {"id": "https://openalex.org/W7", "display_name": "A b c d"}
                        ]
                    },
                ),
                Response(500),
            ]
        )
        often = ["W7", "W1"]
        rest = [f"W{number}" for number in range(100, 160)]

        copies = await find_copies({"W1": ("A, b: C d", 2020)}, [often, often, rest])

        # What was found before the second request failed still counts.
        assert copies == {"W7": "W1"}
        asked = route.calls[0].request.url.params["filter"]
        assert asked.startswith("ids.openalex:W7|W100|")
        assert len(route.calls) == 2

    async def test_asks_nothing_without_papers(self):
        assert await find_copies({}, [["W1"]]) == {}


class TestSelectBackfillTargets:
    def test_skips_no_doi_and_resolved_but_retries_sentinel(self):
        # Row layout: (pdf_id, raw_doi, existing_openalex_id).
        no_doi = (uuid.uuid4(), None, None)
        unresolved = (uuid.uuid4(), "10.1/unres", None)
        resolved = (uuid.uuid4(), "10.1/real", "W123")
        sentinel = (uuid.uuid4(), "10.1/fixed", _OPENALEX_NOT_FOUND)

        targets = select_backfill_targets(
            [no_doi, unresolved, resolved, sentinel], cap=25
        )
        picked = {pid for pid, _ in targets}

        # Unresolved and sentinel rows are (re)checked; no-DOI/resolved skipped.
        assert unresolved[0] in picked
        assert sentinel[0] in picked
        assert no_doi[0] not in picked
        assert resolved[0] not in picked

    def test_respects_cap(self):
        rows = [(uuid.uuid4(), f"10.1/{i}", None) for i in range(30)]
        assert len(select_backfill_targets(rows, cap=5)) == 5


def _work_payload(
    *,
    openalex_id: str = "https://openalex.org/W2741809807",
    title: str | None = "Attention Is All You Need",
    doi: str | None = "https://doi.org/10.48550/arXiv.1706.03762",
    authorships: list | None = None,
    year: int | None = 2017,
    referenced_works: list | None = None,
) -> dict:
    if authorships is None:
        authorships = [
            {
                "author": {"display_name": "Ashish Vaswani"},
            },
            {
                "author": {"display_name": "Noam Shazeer"},
            },
        ]
    return {
        "id": openalex_id,
        "display_name": title,
        "doi": doi,
        "authorships": authorships,
        "publication_year": year,
        "referenced_works": referenced_works or [],
    }


class TestParseWork:
    def test_strips_openalex_and_doi_prefixes(self):
        w = _parse_work(
            _work_payload(
                referenced_works=[
                    "https://openalex.org/W1",
                    "https://openalex.org/W2",
                ]
            )
        )
        assert w.openalex_id == "W2741809807"
        assert w.doi == "10.48550/arXiv.1706.03762"
        assert w.title == "Attention Is All You Need"
        assert w.year == 2017
        assert w.authors == ["Ashish Vaswani", "Noam Shazeer"]
        assert w.referenced_works == ["W1", "W2"]

    def test_missing_fields_tolerated(self):
        w = _parse_work({"id": "https://openalex.org/W9"})
        assert w.openalex_id == "W9"
        assert w.title is None
        assert w.doi is None
        assert w.authors == []
        assert w.year is None
        assert w.referenced_works == []

    def test_short_ids_pass_through(self):
        w = _parse_work(
            {
                "id": "W123",
                "referenced_works": ["W4", "W5"],
            }
        )
        assert w.openalex_id == "W123"
        assert w.referenced_works == ["W4", "W5"]

    def test_authors_capped_at_five(self):
        authorships = [{"author": {"display_name": f"Author {i}"}} for i in range(7)]
        w = _parse_work(_work_payload(authorships=authorships))
        assert len(w.authors) == 5

    def test_doi_without_prefix_kept_as_is(self):
        w = _parse_work(_work_payload(doi="10.1234/abc"))
        assert w.doi == "10.1234/abc"

    def test_normalize_doi(self):
        assert normalize_doi(" HTTPS://DOI.ORG/10.1234/AbC ") == "10.1234/abc"
        assert normalize_doi("doi:10.5555/X") == "10.5555/x"


@pytest.mark.asyncio
class TestFetchWorksByDois:
    @respx.mock
    async def test_batch_maps_normalized_dois_and_deduplicates(self):
        route = respx.get(f"{_BASE_URL}/works").mock(
            return_value=Response(
                200,
                json={
                    "results": [
                        _work_payload(
                            openalex_id="https://openalex.org/W1",
                            doi="https://doi.org/10.1234/ABC",
                        ),
                        _work_payload(
                            openalex_id="https://openalex.org/W2",
                            doi="10.5555/Second",
                        ),
                    ]
                },
            )
        )

        works = await fetch_works_by_dois(
            ["10.1234/abc", "HTTPS://DOI.ORG/10.1234/ABC", "10.5555/SECOND"]
        )

        assert set(works) == {"10.1234/abc", "10.5555/second"}
        assert works["10.1234/abc"].openalex_id == "W1"
        assert route.call_count == 1
        request_url = str(route.calls.last.request.url)
        assert request_url.count("10.1234") == 1

    @respx.mock
    async def test_missing_doi_is_absent_from_mapping(self):
        respx.get(f"{_BASE_URL}/works").mock(
            return_value=Response(
                200,
                json={"results": [_work_payload(doi="10.1234/found")]},
            )
        )

        works = await fetch_works_by_dois(["10.1234/found", "10.1234/missing"])

        assert set(works) == {"10.1234/found"}

    async def test_empty_input_returns_empty_without_call(self):
        assert await fetch_works_by_dois([]) == {}


@pytest.mark.asyncio
class TestFetchWorksBatch:
    @respx.mock
    async def test_batch_resolves_ids(self):
        route = respx.get(f"{_BASE_URL}/works").mock(
            return_value=Response(
                200,
                json={
                    "results": [
                        _work_payload(
                            openalex_id="https://openalex.org/W1",
                            title="Paper One",
                        ),
                        _work_payload(
                            openalex_id="https://openalex.org/W2",
                            title="Paper Two",
                        ),
                    ]
                },
            )
        )
        works = await fetch_works_batch(["W1", "W2"])
        assert len(works) == 2
        assert {w.openalex_id for w in works} == {"W1", "W2"}
        assert route.called
        # Filter param carries the pipe-separated ids.
        request_url = str(route.calls.last.request.url)
        assert "ids.openalex" in request_url

    async def test_empty_input_returns_empty_without_call(self):
        # No respx route registered -> would raise if a call were made.
        assert await fetch_works_batch([]) == []
