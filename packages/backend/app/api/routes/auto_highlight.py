"""Auto-highlight routes. The analysis itself is in auto_highlight_service."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, resolve_api_key_with_quota
from app.core.config import settings
from app.db.models import AnnotationSet, AutoHighlightCache, User
from app.middleware.rate_limit import limiter
from app.modules.jobs import AutoHighlight, enqueue, is_active
from app.schemas.auto_highlight import (
    AutoHighlightCacheResponse,
    AutoHighlightRequest,
    AutoHighlightResponse,
    QuotaResponse,
)
from app.services.auto_highlight_service import cancel_analysis
from app.services.quota_service import quota_service

router = APIRouter()

_MAX_PAGES = 100


@router.post("/analyze", response_model=AutoHighlightResponse, status_code=202)
@limiter.limit(settings.RATE_LIMIT_AUTO_HIGHLIGHT_ANALYZE)
async def analyze_paper(
    request: Request,
    data: AutoHighlightRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Queue a paper analysis for the worker. Returns 202 immediately."""
    sorted_categories = sorted(data.categories)

    resolved_pages = sorted(data.pages) if data.pages else list(range(1, 11))
    if any(p < 1 for p in resolved_pages):
        raise HTTPException(status_code=400, detail="Page numbers must be >= 1")
    if len(resolved_pages) > _MAX_PAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot analyze more than {_MAX_PAGES} pages at once",
        )

    # Reuse existing failed entry or create new cache entry
    existing_result = await db.execute(
        select(AutoHighlightCache).where(
            AutoHighlightCache.pdf_id == data.pdf_id,
            AutoHighlightCache.user_id == current_user.id,
            AutoHighlightCache.categories == sorted_categories,
            AutoHighlightCache.pages == resolved_pages,
        )
    )
    pending_cache = existing_result.scalar_one_or_none()

    # 'pending' or 'running' with no job behind it means the job was lost.
    if pending_cache and pending_cache.status in {"pending", "running"}:
        if await is_active(
            db, AutoHighlight(user_id=current_user.id, cache_id=pending_cache.id)
        ):
            raise HTTPException(status_code=409, detail="Analysis already in progress.")

    feature = (
        "auto_highlight_thorough" if data.tier == "thorough" else "auto_highlight_quick"
    )
    resolution, _quota_result = await resolve_api_key_with_quota(
        current_user,
        db,
        feature,
    )

    if pending_cache:
        if pending_cache.annotation_set_id:
            await db.execute(
                delete(AnnotationSet).where(
                    AnnotationSet.id == pending_cache.annotation_set_id
                )
            )
        pending_cache.status = "pending"
        pending_cache.provider = resolution.provider
        pending_cache.llm_response = None
        pending_cache.reasoning_trace = None
        pending_cache.annotation_set_id = None
        pending_cache.progress_pct = 0
        pending_cache.tier = data.tier
    else:
        pending_cache = AutoHighlightCache(
            pdf_id=data.pdf_id,
            user_id=current_user.id,
            categories=sorted_categories,
            pages=resolved_pages,
            status="pending",
            provider=resolution.provider,
            tier=data.tier,
        )
        db.add(pending_cache)

    await db.flush()
    job = AutoHighlight(user_id=current_user.id, cache_id=pending_cache.id)
    if not await enqueue(db, job):
        # Cancelled a moment ago, and still finishing the step it was on.
        raise HTTPException(
            status_code=409,
            detail="The cancelled analysis is still stopping. Try again in a moment.",
        )
    await db.commit()

    return AutoHighlightResponse(
        cache_id=pending_cache.id,
        from_cache=False,
        highlights_count=0,
    )


@router.get("/cache/entry/{cache_id}", response_model=AutoHighlightCacheResponse)
async def get_cache_entry(
    cache_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get status of a specific cache entry (for polling)."""
    result = await db.execute(
        select(AutoHighlightCache).where(
            AutoHighlightCache.id == cache_id,
            AutoHighlightCache.user_id == current_user.id,
        )
    )
    cache_row = result.scalar_one_or_none()
    if not cache_row:
        raise HTTPException(status_code=404, detail="Cache entry not found")
    return cache_row


@router.post(
    "/cache/entry/{cache_id}/cancel",
    response_model=AutoHighlightCacheResponse,
)
async def cancel_cache_entry(
    cache_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Cancel a pending or running analysis."""
    result = await db.execute(
        select(AutoHighlightCache).where(
            AutoHighlightCache.id == cache_id,
            AutoHighlightCache.user_id == current_user.id,
        )
    )
    cache_row = result.scalar_one_or_none()
    if not cache_row:
        raise HTTPException(status_code=404, detail="Cache entry not found")
    return await cancel_analysis(db, cache_row)


@router.get("/cache/{pdf_id}", response_model=list[AutoHighlightCacheResponse])
async def list_cache(
    pdf_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List all cached analyses for a PDF (including pending and failed)."""
    result = await db.execute(
        select(AutoHighlightCache)
        .where(
            AutoHighlightCache.pdf_id == pdf_id,
            AutoHighlightCache.user_id == current_user.id,
        )
        .order_by(AutoHighlightCache.created_at.desc())
    )
    return result.scalars().all()


@router.delete("/cache/{cache_id}", status_code=204)
async def delete_cache(
    cache_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Delete a cached result and its annotation set."""
    result = await db.execute(
        select(AutoHighlightCache).where(
            AutoHighlightCache.id == cache_id,
            AutoHighlightCache.user_id == current_user.id,
        )
    )
    cache_row = result.scalar_one_or_none()
    if not cache_row:
        raise HTTPException(status_code=404, detail="Cache entry not found")

    if cache_row.annotation_set_id:
        await db.execute(
            delete(AnnotationSet).where(AnnotationSet.id == cache_row.annotation_set_id)
        )
    await db.execute(
        delete(AutoHighlightCache).where(AutoHighlightCache.id == cache_id)
    )
    await db.commit()


@router.get("/quota", response_model=QuotaResponse)
async def get_quota(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get current usage quota and API key status."""
    snapshot = await quota_service.get_all_quotas(
        current_user.id, db, tier=current_user.tier
    )

    return QuotaResponse(
        credits_remaining=snapshot.credits_remaining,
        credits_total=snapshot.credits_total,
        reset_at=snapshot.reset_at,
        has_own_key=snapshot.has_own_key,
        providers=snapshot.providers,
        conversation_source=snapshot.conversation_source,
        analysis_source=snapshot.analysis_source,
        tier=snapshot.tier,
    )
