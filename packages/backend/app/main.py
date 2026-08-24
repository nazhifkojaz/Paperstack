import asyncio
from contextlib import asynccontextmanager, suppress
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi.errors import RateLimitExceeded

from app.core.config import settings
from app.core.http_client import HTTPClientState
from app.db.engine import SessionLocal
from app.services.config_service import config_service, refresh_config_periodically
from app.middleware.security import SecurityHeadersMiddleware
from app.middleware.rate_limit import limiter, rate_limit_exceeded_handler
from app.api.routes import (
    auth,
    pdfs,
    collections,
    tags,
    annotations,
    citations,
    sharing,
    api_keys,
    summaries,
)
from app.api.routes import settings as settings_routes
from app.api.routes import auto_highlight, chat
from app.api.routes import (
    admin_audit,
    admin_dashboard,
    admin_models,
    admin_settings,
    admin_tiers,
    admin_users,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager.

    Initializes shared resources on startup and cleans up on shutdown.
    """
    HTTPClientState.init_http_clients(app)

    # Warm the runtime-config cache before serving, so the first request reads
    # the live catalog rather than the built-in fallback. A failure here is
    # logged and swallowed inside refresh() — the app still boots on the
    # fallback catalog rather than refusing to start on a database blip.
    async with SessionLocal() as session:
        await config_service.refresh(session)

    refresh_task = asyncio.create_task(refresh_config_periodically(SessionLocal))

    try:
        yield
    finally:
        refresh_task.cancel()
        with suppress(asyncio.CancelledError):
            await refresh_task
        await HTTPClientState.close_http_clients(app)


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    lifespan=lifespan,
)

app.state.limiter = limiter

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.FRONTEND_URL],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(SecurityHeadersMiddleware)

app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)


@app.get("/health")
async def health_check():
    return {"status": "ok", "version": settings.VERSION}


app.include_router(auth.router, prefix=f"{settings.API_V1_STR}/auth")
app.include_router(pdfs.router, prefix=f"{settings.API_V1_STR}/pdfs", tags=["pdfs"])
app.include_router(
    summaries.router,
    prefix=f"{settings.API_V1_STR}/pdfs",
    tags=["summaries"],
)
app.include_router(
    collections.router,
    prefix=f"{settings.API_V1_STR}/collections",
    tags=["collections"],
)
app.include_router(tags.router, prefix=f"{settings.API_V1_STR}/tags", tags=["tags"])
app.include_router(
    annotations.router,
    prefix=f"{settings.API_V1_STR}/annotations",
    tags=["annotations"],
)
app.include_router(
    citations.router, prefix=f"{settings.API_V1_STR}/pdfs", tags=["citations"]
)
app.include_router(
    citations.global_router,
    prefix=f"{settings.API_V1_STR}/citations",
    tags=["citations"],
)
app.include_router(sharing.router, prefix=f"{settings.API_V1_STR}", tags=["sharing"])
app.include_router(
    sharing.public_router, prefix=f"{settings.API_V1_STR}", tags=["sharing"]
)
app.include_router(
    settings_routes.router, prefix=f"{settings.API_V1_STR}/settings", tags=["settings"]
)
app.include_router(
    api_keys.router, prefix=f"{settings.API_V1_STR}/settings", tags=["settings"]
)

# Admin console. Every route in these modules depends on require_admin; the
# shared prefix is presentational, not the authorization boundary.
for _admin_router in (
    admin_models.router,
    admin_tiers.router,
    admin_users.router,
    admin_settings.router,
    admin_audit.router,
    admin_dashboard.router,
):
    app.include_router(
        _admin_router, prefix=f"{settings.API_V1_STR}/admin", tags=["admin"]
    )
app.include_router(
    auto_highlight.router,
    prefix=f"{settings.API_V1_STR}/auto-highlight",
    tags=["auto-highlight"],
)
app.include_router(chat.router, prefix=f"{settings.API_V1_STR}/chat", tags=["chat"])
