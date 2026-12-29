"""Test configuration for Paperstack backend tests.

Uses PostgreSQL via testcontainers to match production behavior.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncGenerator, Generator

import boto3
import pytest
import pytest_asyncio
import respx
from httpx import AsyncClient, ASGITransport, Response
from moto import mock_aws
from pgqueuer.db import AsyncpgDriver
from pgqueuer.queries import Queries
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy import delete, text
from testcontainers.postgres import PostgresContainer


def pytest_configure(config):
    """Configure test environment before any test modules are loaded."""
    from slowapi import Limiter
    from app.middleware.rate_limit import get_identifier
    from app.main import app

    app.state.limiter = Limiter(
        key_func=get_identifier, default_limits=["1000000/minute"]
    )


from app.main import app  # noqa: E402
from app.db.models import Base, User, UserOAuthAccount  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.modules.files import paper_files  # noqa: E402
from tests.fixtures.pdf import MINIMAL_PDF  # noqa: E402


@pytest.fixture(scope="session")
def postgres_container() -> Generator[PostgresContainer, None, None]:
    """Start a PostgreSQL container with pgvector for the test session.

    This container is reused across all tests for speed. When
    TEST_DATABASE_URL is set (machines without a Docker daemon — e.g. a
    local server started via `pgserver`), tests run against that server
    instead; it must provide the pgvector extension.
    """

    class _ExternalPostgres:
        def get_connection_url(self) -> str:
            return os.environ["TEST_DATABASE_URL"]

    external_url = os.environ.get("TEST_DATABASE_URL")
    if external_url:
        yield _ExternalPostgres()  # type: ignore[misc]
        return

    # Use pgvector-enabled image and enable the extension
    with PostgresContainer("pgvector/pgvector:pg17") as postgres:
        # Wait for the container to be ready
        postgres.get_connection_url()
        yield postgres


@pytest.fixture(scope="session")
def test_engine(postgres_container: PostgresContainer):
    """Create a SQLAlchemy engine connected to the test container."""
    from sqlalchemy.pool import NullPool

    connection_url = postgres_container.get_connection_url()
    # Convert postgresql+psycopg2:// to postgresql+asyncpg:// for async SQLAlchemy
    async_url = connection_url.replace(
        "postgresql+psycopg2://", "postgresql+asyncpg://"
    )
    async_url = async_url.replace("postgresql://", "postgresql+asyncpg://")

    # Use NullPool to avoid connection sharing issues across tests
    # Each test will get its own fresh connection
    engine = create_async_engine(
        async_url,
        echo=False,
        poolclass=NullPool,
    )
    yield engine

    # Dispose the engine synchronously (create_async_engine returns a regular object)
    # The disposal will be handled when the engine is garbage collected
    # or we can run it in an event loop if needed


async def queue_tables(conn: AsyncConnection) -> Queries:
    """PgQueuer on this connection, to manage or inspect the queue's tables."""
    raw = await conn.get_raw_connection()
    return Queries(AsyncpgDriver(raw.driver_connection))


@pytest_asyncio.fixture(scope="session")
async def _db_tables(test_engine):
    """Create all database tables once per test session.

    Tables are then reused across all tests via savepoint rollback,
    eliminating per-test create_all/drop_all overhead.
    """
    async with test_engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.execute(text("CREATE SCHEMA IF NOT EXISTS training_data"))
        await conn.run_sync(Base.metadata.create_all)
        await (await queue_tables(conn)).install()
    yield
    async with test_engine.begin() as conn:
        await (await queue_tables(conn)).uninstall()
        await conn.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture(scope="function")
async def db_session(test_engine, _db_tables) -> AsyncGenerator[AsyncSession, None]:
    """Create a fresh database session for each test using savepoint rollback.

    Each test runs inside a savepoint that is rolled back after the
    test completes, so tests are isolated without DDL overhead.
    """
    async with test_engine.connect() as conn:
        tx = await conn.begin()
        await conn.begin_nested()
        session = AsyncSession(bind=conn, expire_on_commit=False)
        yield session
        await tx.rollback()


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Create an HTTP test client with database dependency override."""
    from app.api import deps

    async def override_get_db():
        yield db_session

    app.dependency_overrides[deps.get_db] = override_get_db

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as ac:
            yield ac
    finally:
        app.dependency_overrides = {}


@pytest_asyncio.fixture
async def concurrent_session_factory(test_engine, _db_tables):
    """Create independent committed sessions for lock/concurrency tests."""
    return async_sessionmaker(test_engine, expire_on_commit=False, autoflush=False)


@pytest.fixture
def job_sessions(concurrent_session_factory, monkeypatch):
    """Point the sessions that background jobs open for themselves at the test database."""
    for module in (
        "auto_highlight_service",
        "file_copy_service",
        "graph_service",
        "indexing_service",
        "insight_service",
        "job_access",
        "runtime",
        "suggestion_service",
        "summary_service",
    ):
        monkeypatch.setattr(
            f"app.services.{module}.SessionLocal", concurrent_session_factory
        )
    for module in ("account.deletion", "account.export", "library.details"):
        monkeypatch.setattr(
            f"app.modules.{module}.SessionLocal", concurrent_session_factory
        )
    return concurrent_session_factory


@pytest_asyncio.fixture
async def concurrent_clients(concurrent_session_factory):
    """Two HTTP clients whose requests each receive a fresh DB session."""
    from app.api import deps

    previous_overrides = app.dependency_overrides.copy()

    async def override_get_db():
        async with concurrent_session_factory() as session:
            try:
                yield session
            finally:
                await session.rollback()

    app.dependency_overrides[deps.get_db] = override_get_db
    transport = ASGITransport(app=app)
    try:
        async with (
            AsyncClient(transport=transport, base_url="http://test") as first,
            AsyncClient(transport=transport, base_url="http://test") as second,
        ):
            yield first, second
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)


@pytest_asyncio.fixture
async def concurrent_user(concurrent_session_factory) -> AsyncGenerator[User, None]:
    """A committed user visible to independent request transactions."""
    from app.core import security

    user = User(
        id=uuid.uuid4(),
        github_id=uuid.uuid4().int % 2_000_000_000 + 10_000_000,
        github_login=f"concurrent-{uuid.uuid4().hex}",
        display_name="Concurrent User",
        avatar_url="https://example.com/concurrent.png",
        access_token=security.encrypt_token("gh_concurrent_token"),
        profile_completed_at=datetime.now(timezone.utc),
    )
    async with concurrent_session_factory() as session:
        session.add(user)
        await session.commit()

    try:
        yield user
    finally:
        async with concurrent_session_factory() as session:
            await session.execute(delete(User).where(User.id == user.id))
            await session.execute(text("DELETE FROM pgqueuer"))
            await session.commit()


@pytest_asyncio.fixture
async def admin_client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Create an authenticated HTTP client with admin user."""
    from app.api import deps
    from app.core import security

    now = datetime.now(timezone.utc)
    admin_user = User(
        github_id=999999,
        github_login="admin",
        display_name="Admin User",
        role="admin",
        avatar_url="https://example.com/admin.png",
        access_token=security.encrypt_token("gh_admin_token"),
        created_at=now,
        updated_at=now,
        profile_completed_at=now,
    )
    db_session.add(admin_user)
    await db_session.commit()
    await db_session.refresh(admin_user)

    async def override_get_db():
        yield db_session

    async def override_get_current_user():
        return admin_user

    app.dependency_overrides[deps.get_db] = override_get_db
    app.dependency_overrides[deps.get_current_user] = override_get_current_user

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as ac:
            yield ac
    finally:
        app.dependency_overrides = {}


@pytest_asyncio.fixture
async def test_user(db_session: AsyncSession) -> User:
    """Create a test user in the database."""
    from app.core import security

    now = datetime.now(timezone.utc)
    user = User(
        github_id=123456,
        github_login="testuser",
        display_name="Test User",
        avatar_url="https://example.com/avatar.png",
        access_token=security.encrypt_token("gh_test_token"),
        created_at=now,
        updated_at=now,
        # An established account, which is what almost every suite means by
        # "a user": deps.require_profile_completed gates every router except
        # /auth, /profile, and /admin, so a fixture left mid-signup would 403
        # on the whole app. The signup suite overrides this back to None.
        profile_completed_at=now,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    # Create OAuth account so storage factory can resolve the backend
    oauth = UserOAuthAccount(
        user_id=user.id,
        provider="github",
        provider_user_id=str(user.github_id),
        encrypted_access_token=security.encrypt_token("gh_test_token"),
        extra_data={"github_login": user.github_login},
    )
    db_session.add(oauth)
    await db_session.commit()

    return user


@pytest_asyncio.fixture
async def test_user_2(db_session: AsyncSession) -> User:
    """Create a second test user in the database."""
    from app.core import security

    now = datetime.now(timezone.utc)
    user = User(
        github_id=789012,
        github_login="testuser2",
        display_name="Second User",
        avatar_url="https://example.com/avatar2.png",
        access_token=security.encrypt_token("gh_test_token_2"),
        created_at=now,
        updated_at=now,
        profile_completed_at=now,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    oauth = UserOAuthAccount(
        user_id=user.id,
        provider="github",
        provider_user_id=str(user.github_id),
        encrypted_access_token=security.encrypt_token("gh_test_token_2"),
        extra_data={"github_login": user.github_login},
    )
    db_session.add(oauth)
    await db_session.commit()

    return user


@pytest.fixture
def auth_headers(test_user: User) -> dict[str, str]:
    """Create authentication headers for the test user."""
    access_token = create_access_token(test_user.id)
    return {"Authorization": f"Bearer {access_token}"}


@pytest.fixture
def auth_headers_2(test_user_2: User) -> dict[str, str]:
    """Create authentication headers for the second test user."""
    access_token = create_access_token(test_user_2.id)
    return {"Authorization": f"Bearer {access_token}"}


@pytest.fixture
def expired_token(test_user: User) -> str:
    """Create an expired JWT token for testing."""
    from jose import jwt
    from app.core.security import SECRET_KEY, ALGORITHM

    expire = datetime.now(timezone.utc) - timedelta(hours=1)
    to_encode = {"exp": expire, "sub": str(test_user.id), "type": "access"}
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


@pytest.fixture
def invalid_token() -> str:
    """Return an invalid token string."""
    return "invalid.token.here"


@pytest.fixture
def mock_github_api() -> Generator[respx.MockRouter, None, None]:
    """Mock GitHub API responses for testing."""
    respx.start()

    respx.post("https://github.com/login/oauth/access_token").mock(
        return_value=Response(
            200,
            json={"access_token": "gh_test_token", "token_type": "bearer"},
        )
    )

    respx.get("https://api.github.com/user").mock(
        return_value=Response(
            200,
            json={
                "id": 123456,
                "login": "testuser",
                "name": "Test User",
                "email": "test@example.com",
                "avatar_url": "https://example.com/avatar.png",
            },
        )
    )

    respx.get("https://api.github.com/user/emails").mock(
        return_value=Response(
            200,
            json=[{"email": "test@example.com", "primary": True, "verified": True}],
        )
    )

    respx.get("https://api.github.com/repos/testuser/paperstack-library").mock(
        return_value=Response(404, json={"message": "Not Found"})
    )

    respx.post("https://api.github.com/user/repos").mock(
        return_value=Response(
            201,
            json={
                "name": "paperstack-library",
                "full_name": "testuser/paperstack-library",
                "html_url": "https://github.com/testuser/paperstack-library",
            },
        )
    )

    # Mock GET requests for PDF content from GitHub API
    # When Accept header is application/vnd.github.v3.raw, return raw PDF bytes
    def side_effect_get_pdf(request):
        if "application/vnd.github.v3.raw" in request.headers.get("accept", ""):
            return Response(200, content=MINIMAL_PDF)
        else:
            # Return JSON metadata response
            return Response(
                200,
                json={"content": {"sha": "abc123def456", "name": "test.pdf"}},
            )

    respx.get(
        host__regex=r"api\.github\.com", path__regex=r"/repos/.*contents/.*"
    ).mock(side_effect=side_effect_get_pdf)

    # Mock PUT requests for uploading PDFs
    respx.put(
        host__regex=r"api\.github\.com", path__regex=r"/repos/.*contents/.*"
    ).mock(
        return_value=Response(
            201,
            json={"content": {"sha": "abc123def456", "name": "test.pdf"}},
        )
    )

    respx.route(
        host__regex=r"raw\.githubusercontent\.com", path__regex=r"/.*\.pdf"
    ).mock(return_value=Response(200, content=MINIMAL_PDF))

    respx.delete(host__regex=r"api\.github\.com").mock(return_value=Response(200))

    yield respx
    respx.stop()


@pytest.fixture
def mock_crossref_api() -> Generator[respx.MockRouter, None, None]:
    """Mock CrossRef API responses for testing."""
    respx.start()

    # Mock both content types using a single side_effect that checks Accept header
    def side_effect_combined(request):
        accept_header = request.headers.get("Accept", "")
        if "10.1234/test.doi.12345" in request.url.path:
            # BibTeX content negotiation
            if "application/x-bibtex" in accept_header:
                return Response(
                    200,
                    text="@article{test2024,\n  title = {Test Paper Title},\n  author = {Doe, John and Smith, Jane},\n  year = {2024}\n}",
                )
            # CSL-JSON content negotiation (default)
            return Response(
                200,
                json={
                    "title": ["Test Paper Title"],
                    "author": [
                        {"given": "John", "family": "Doe"},
                        {"given": "Jane", "family": "Smith"},
                    ],
                    "issued": {"date-parts": [[2024, 1, 1]]},
                    "type": "journal-article",
                },
            )
        # Not found for other DOIs
        return Response(404, text="Not Found")

    respx.route(host__regex=r"doi\.org").mock(side_effect=side_effect_combined)

    yield respx
    respx.stop()


@pytest.fixture
def mock_openlibrary_api() -> Generator[respx.MockRouter, None, None]:
    """Mock Open Library API responses for testing."""
    respx.start()

    # Successful book lookup - use URL pattern for specificity
    respx.get("https://openlibrary.org/api/books").mock(
        return_value=Response(
            200,
            json={
                "ISBN:0262033844": {
                    "title": "Introduction to Algorithms",
                    "authors": [{"name": "Thomas H. Cormen"}],
                    "publish_date": "2009",
                    "publishers": [{"name": "MIT Press"}],
                }
            },
        )
    )

    yield respx
    respx.stop()


@pytest.fixture
def mock_openlibrary_api_not_found() -> Generator[respx.MockRouter, None, None]:
    """Mock Open Library API for not found responses."""
    respx.start()

    # Empty response means not found (Open Library returns 200 with empty dict)
    respx.get("https://openlibrary.org/api/books").mock(
        return_value=Response(200, json={})
    )

    yield respx
    respx.stop()


@pytest.fixture
def mock_crossref_api_not_found() -> Generator[respx.MockRouter, None, None]:
    """Mock CrossRef API for not found responses."""
    respx.start()

    # Mock both BibTeX and JSON content negotiation to return 404
    respx.get("https://doi.org/10.9999/nonexistent").mock(
        return_value=Response(404, text="Not Found")
    )

    yield respx
    respx.stop()


@pytest.fixture
def paper_storage(monkeypatch) -> Generator[Any, None, None]:
    """File hosting switched on, with S3 played by moto. Yields the boto3 bucket."""
    endpoint = "https://files.test"
    monkeypatch.setenv("MOTO_S3_CUSTOM_ENDPOINTS", endpoint)
    monkeypatch.setattr(settings, "FILES_ENDPOINT_URL", endpoint)
    monkeypatch.setattr(settings, "FILES_BUCKET", "papers")
    monkeypatch.setattr(settings, "FILES_ACCESS_KEY_ID", "test")
    monkeypatch.setattr(settings, "FILES_SECRET_ACCESS_KEY", "test")
    paper_files.cache_clear()
    with mock_aws():
        s3 = boto3.resource(
            "s3",
            endpoint_url=endpoint,
            region_name="us-east-1",
            aws_access_key_id="test",
            aws_secret_access_key="test",
        )
        yield s3.create_bucket(Bucket="papers")
    paper_files.cache_clear()


@pytest.fixture
def sample_pdf_bytes() -> bytes:
    """Generate a minimal valid PDF for testing."""
    return MINIMAL_PDF


@pytest.fixture
def sample_bibtex() -> str:
    """Return a sample BibTeX citation string."""
    return "@article{test2024, title={Test Paper Title}, author={Doe, John}, journal={Journal of Tests}, year={2024}}"


@pytest.fixture(autouse=True)
def set_test_env_vars(monkeypatch) -> None:
    """Set required environment variables for all tests."""
    # These will be overridden by the actual database connection
    monkeypatch.setenv("JWT_SECRET", "test_secret_for_jwt_signing")
    monkeypatch.setenv("ENCRYPTION_KEY", "test_encryption_key_32_bytes_long")
    monkeypatch.setenv("GITHUB_CLIENT_ID", "test_github_client_id")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "test_github_client_secret")
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:5173")
    # Clear LLM API keys to prevent real API calls during tests
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setenv("OPENCODE_API_KEY", "")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # Also patch the settings object directly since pydantic-settings may cache values
    from app.core.config import settings

    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", None)
    monkeypatch.setattr(settings, "OPENCODE_API_KEY", None)
    # A key in a developer's local .env would otherwise reach the process-wide
    # Claude client; tests that exercise Claude inject a stub client instead.
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", None)
    from app.core import anthropic_client

    monkeypatch.setattr(anthropic_client, "_client", None)


@pytest.fixture
def claude_catalog(monkeypatch):
    """The Claude rollout catalog, cached on the process-wide config_service.

    PaperFast served by Haiku 5.5 (every tier), PaperSmart by Sonnet 5.5
    (paid tier only), each falling back to the OpenCode model it used to be.
    Returns the entries so a test can tweak one in place.
    """
    from app.core.config import settings
    from app.services.config_service import _fallback_catalog, config_service

    entries = []
    for entry in _fallback_catalog():
        entry = dict(entry)
        if entry["id"] == "paper-fast":
            entry.update(
                provider="anthropic",
                upstream_model="claude-haiku-5-5",
                fallback_model="deepseek-v4-flash",
            )
        elif entry["id"] == "paper-smart":
            entry.update(
                provider="anthropic",
                upstream_model="claude-sonnet-5-5",
                fallback_model="glm-5.3",
                min_tier="paid",
            )
        entries.append(entry)
    monkeypatch.setattr(config_service, "_models", entries)
    monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "ox-alpha-free")
    return entries
