"""Shared test helpers for mocking quota/API-key resolution results."""

import asyncio
from unittest.mock import MagicMock

from httpx import Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.quota_service import quota_service


TEST_EMBEDDING = [0.01] * 1024


def init_http_clients() -> None:
    """Initialize HTTP clients on app state if not already present."""
    from app.main import app
    from app.core.http_client import HTTPClientState

    if not hasattr(app.state, "llm_http_client"):
        HTTPClientState.init_http_clients(app)


async def override_get_llm_http_client():
    """Override LLM HTTP client dependency for tests."""
    init_http_clients()
    from app.main import app
    from app.core.http_client import HTTPClientState

    yield HTTPClientState.get_llm_client(app)


async def override_get_embedding_http_client():
    """Override embedding HTTP client dependency for tests."""
    init_http_clients()
    from app.main import app
    from app.core.http_client import HTTPClientState

    yield HTTPClientState.get_embedding_client(app)


def setup_http_client_mocks() -> None:
    """Wire the shared HTTP-client overrides into app deps."""
    init_http_clients()
    from app.api import deps

    deps.get_llm_http_client = override_get_llm_http_client
    deps.get_embedding_http_client = override_get_embedding_http_client


async def queued_jobs(db: AsyncSession) -> list[str]:
    """Keys of the jobs waiting for the worker, in the order it would take them."""
    rows = await db.execute(
        text(
            "SELECT dedupe_key FROM pgqueuer WHERE status = 'queued'"
            " ORDER BY priority DESC, id"
        )
    )
    return list(rows.scalars())


class GatedSummaryResolver:
    """Hold the first quota resolution so a second request contends on its lock."""

    def __init__(self) -> None:
        self.first_entered = asyncio.Event()
        self.release_first = asyncio.Event()
        self.second_entered = asyncio.Event()
        self.call_count = 0

    async def __call__(self, user, db, feature, *, commit=True):
        assert feature == "summary"
        assert commit is False
        self.call_count += 1
        if self.call_count == 1:
            self.first_entered.set()
            await self.release_first.wait()
        else:
            self.second_entered.set()

        quota_result = await quota_service.check_credits(user.id, db)
        resolution = MagicMock(
            provider="opencode-go",
            api_key="test-key",
            model=None,
            is_in_house=True,
        )
        return resolution, quota_result


def make_quota_result(
    remaining: int = 5,
    unlimited: bool = False,
) -> MagicMock:
    return MagicMock(
        remaining=remaining,
        unlimited=unlimited,
    )


def make_resolve_result(
    provider: str = "opencode",
    api_key: str = "test-key",
    model: str | None = None,
    is_in_house: bool = True,
    remaining: int = 5,
    unlimited: bool = False,
) -> tuple[MagicMock, MagicMock]:
    resolution = MagicMock(
        provider=provider,
        api_key=api_key,
        model=model,
        is_in_house=is_in_house,
    )
    return resolution, make_quota_result(
        remaining=remaining,
        unlimited=unlimited,
    )


def publisher(respx_mock, doi: str, title: str) -> None:
    """Have a paper registered under a DOI, by Patrick Lewis in 2020."""

    def answer(request):
        if "bibtex" in request.headers["accept"]:
            return Response(200, text="@article{their_key}")
        author = [{"given": "Patrick", "family": "Lewis"}]
        issued = {"date-parts": [[2020]]}
        return Response(200, json={"title": title, "author": author, "issued": issued})

    respx_mock.get(f"https://doi.org/{doi}").mock(side_effect=answer)
