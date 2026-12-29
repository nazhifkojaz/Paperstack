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

# Requests come through Nginx on the host. Without the last option, every visitor
# would seem to have Nginx's address, and all of them would share one rate limit.
# Not "*": that would let visitors choose the address themselves. Nginx already
# keeps a log of all requests, and deletes it in time, which the privacy page
# promises. So there is no second one here.
CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--forwarded-allow-ips", "127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16", "--no-access-log"]
