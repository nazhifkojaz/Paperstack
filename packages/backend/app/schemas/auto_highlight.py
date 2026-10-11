from datetime import date, datetime
from typing import Literal, Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


class AutoHighlightRequest(BaseModel):
    pdf_id: UUID
    categories: list[str] = Field(
        default=["findings"],
        min_length=1,
        description="Categories to highlight",
    )
    pages: Optional[list[int]] = Field(
        default=None,
        description="Page numbers to analyze (1-indexed). None = pages 1-10.",
    )
    tier: Literal["quick", "thorough"] = Field(
        default="quick",
        description="Quick: single-call retrieve-then-extract. Thorough: sequential batches.",
    )


class AutoHighlightResponse(BaseModel):
    cache_id: UUID
    annotation_set_id: Optional[UUID] = None
    from_cache: bool
    highlights_count: int
    pages_analyzed: str = "pending"


class AutoHighlightCacheResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    categories: list[str]  # JSONB
    pages: list[int]  # JSONB
    status: str
    progress_pct: int = 0
    tier: str = "quick"
    created_at: datetime
    annotation_set_id: Optional[UUID] = None
    error_message: Optional[str] = None


class QuotaResponse(BaseModel):
    """One daily credit budget, replacing the five per-feature counters.

    Both figures are whole credits, not the stored millicredits, and both are
    -1 when the tier has no ceiling — the UI shows "Unlimited" rather than a
    countdown that never moves.
    """

    credits_remaining: float
    credits_total: float
    reset_at: date
    has_own_key: bool
    # The user's connected keys: 'openrouter', 'opencode'.
    providers: list[str]
    # Who pays for each pick. Credits only move for 'paperstack'.
    conversation_source: str = "paperstack"
    analysis_source: str = "paperstack"
    tier: str = "free"
