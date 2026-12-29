FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app/packages/backend

COPY packages/backend/pyproject.toml packages/backend/uv.lock ./
RUN uv sync --frozen --no-dev

# Without this, every `uv run` below and in the deploy job re-syncs the project
# with its dev tools: each new container would download them before starting, and
# fail to start if PyPI were unreachable.
ENV UV_NO_SYNC=1

COPY packages/backend/alembic.ini ./
COPY packages/backend/alembic ./alembic
COPY packages/backend/app ./app

EXPOSE 8000

CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
