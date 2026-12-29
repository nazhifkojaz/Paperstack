import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from slowapi.errors import RateLimitExceeded

from app.api import deps
from app.core.config import settings
from app.core.http_client import HTTPClientState
from app.modules.about import router as about_router
from app.modules.account import router as account_router
from app.modules.auth import router as sign_in_router
from app.modules.collections import router as collections_router
from app.modules.library import router as library_router
from app.modules.reader import router as reader_router
from app.modules.files import FileMissingError, FileStorageError
from app.services.runtime import runtime
from app.services.storage_room import StorageFullError
from app.middleware.security import SecurityHeadersMiddleware
from app.middleware.rate_limit import limiter, rate_limit_exceeded_handler
from app.api.routes import (
    auth,
    pdfs,
    collections,
    tags,
    annotations,
    citations,
    profile,
    api_keys,
    summaries,
)
from app.api.routes import settings as settings_routes
from app.api.routes import auto_highlight, chat
from app.api.routes import (
    admin_audit,
    admin_dashboard,
    admin_files,
    admin_jobs,
    admin_models,
    admin_settings,
    admin_tiers,
    admin_users,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager.

    Initializes shared resources on startup and cleans up on shutdown.
    """
    HTTPClientState.init_http_clients(app)
    try:
        async with runtime():
            yield
    finally:
        await HTTPClientState.close_http_clients(app)


def operation_id(route: APIRoute) -> str:
    """Name each endpoint after its function in the API schema.

    The generated TypeScript client uses these names, so `list_pdfs` becomes
    `listPdfs()`. They must be unique across the app (tests/test_openapi.py).
    """
    return route.name


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    lifespan=lifespan,
    generate_unique_id_function=operation_id,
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


@app.exception_handler(StorageFullError)
async def storage_full_error(request: Request, exc: StorageFullError) -> JSONResponse:
    return JSONResponse(status_code=413, content={"detail": str(exc)})


@app.exception_handler(FileStorageError)
async def file_storage_error(request: Request, exc: FileStorageError) -> JSONResponse:
    logger.error("File storage failed on %s: %s", request.url.path, exc)
    missing = isinstance(exc, FileMissingError)
    return JSONResponse(
        status_code=502,
        content={
            "detail": "This paper's file is missing."
            if missing
            else "The file storage can't be reached right now. Please try again."
        },
    )


@app.get("/health")
async def health_check():
    return {"status": "ok", "version": settings.VERSION}


# The onboarding gate, applied at the router rather than per route so that a
# new endpoint is covered by existing rather than by remembering. /auth and
# /profile are excluded — they are how an unfinished account reads itself and
# claims a handle — and so is /admin, which sits behind require_admin already
# and is the surface you need in order to unstick an account.
setup_required = [Depends(deps.require_profile_completed)]

app.include_router(auth.router, prefix=f"{settings.API_V1_STR}/auth")
app.include_router(sign_in_router, prefix="/v2/auth", tags=["sign-in"])
app.include_router(about_router, prefix="/v2/about", tags=["about"])
app.include_router(
    account_router, prefix="/v2/account", tags=["account"], dependencies=setup_required
)
app.include_router(
    library_router,
    prefix="/v2",
    tags=["library"],
    dependencies=setup_required,
)
app.include_router(
    reader_router, prefix="/v2", tags=["reader"], dependencies=setup_required
)
app.include_router(
    collections_router,
    prefix="/v2/collections",
    tags=["collections"],
    dependencies=setup_required,
)
app.include_router(
    pdfs.router,
    prefix=f"{settings.API_V1_STR}/pdfs",
    tags=["pdfs"],
    dependencies=setup_required,
)
app.include_router(
    summaries.router,
    prefix=f"{settings.API_V1_STR}/pdfs",
    tags=["summaries"],
    dependencies=setup_required,
)
app.include_router(
    collections.router,
    prefix=f"{settings.API_V1_STR}/collections",
    tags=["collections"],
    dependencies=setup_required,
)
app.include_router(
    tags.router,
    prefix=f"{settings.API_V1_STR}/tags",
    tags=["tags"],
    dependencies=setup_required,
)
app.include_router(
    profile.router, prefix=f"{settings.API_V1_STR}/profile", tags=["profile"]
)
app.include_router(
    annotations.router,
    prefix=f"{settings.API_V1_STR}/annotations",
    tags=["annotations"],
    dependencies=setup_required,
)
app.include_router(
    citations.router,
    prefix=f"{settings.API_V1_STR}/pdfs",
    tags=["citations"],
    dependencies=setup_required,
)
app.include_router(
    citations.global_router,
    prefix=f"{settings.API_V1_STR}/citations",
    tags=["citations"],
    dependencies=setup_required,
)
app.include_router(
    settings_routes.router,
    prefix=f"{settings.API_V1_STR}/settings",
    tags=["settings"],
    dependencies=setup_required,
)
app.include_router(
    api_keys.router,
    prefix=f"{settings.API_V1_STR}/settings",
    tags=["settings"],
    dependencies=setup_required,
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
    admin_files.router,
    admin_jobs.router,
):
    app.include_router(
        _admin_router, prefix=f"{settings.API_V1_STR}/admin", tags=["admin"]
    )
app.include_router(
    auto_highlight.router,
    prefix=f"{settings.API_V1_STR}/auto-highlight",
    tags=["auto-highlight"],
    dependencies=setup_required,
)
app.include_router(
    chat.router,
    prefix=f"{settings.API_V1_STR}/chat",
    tags=["chat"],
    dependencies=setup_required,
)
