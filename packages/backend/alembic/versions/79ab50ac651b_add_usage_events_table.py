"""add usage_events telemetry table

Append-only ops telemetry for the admin usage dashboard: one row per LLM
call with token-level granularity (input / output / cached). Lives in the
public schema — ops data, not training_data. Rows are written exclusively
by usage_service.record_usage_event and are never updated or deleted.

Revision ID: 79ab50ac651b
Revises: 46fc31e40862
Create Date: 2026-08-23
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "79ab50ac651b"
down_revision = "46fc31e40862"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "usage_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        # Null reserved for system/background jobs.
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=True,
        ),
        # chat | explain_paraphrase | auto_highlight_quick | auto_highlight_thorough
        # | summary | collection_insight | paper_queries
        sa.Column("feature", sa.String(length=32), nullable=False),
        # openrouter | opencode
        sa.Column("provider", sa.String(length=20), nullable=False),
        # Resolved model actually used (post-fallback).
        sa.Column("model", sa.Text(), nullable=False),
        # app | byok — who bears the cost.
        sa.Column("key_mode", sa.String(length=10), nullable=False),
        # All three token columns are nullable: providers differ in what
        # they report; null means "not reported", never zero.
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cached_tokens", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        # ok | error
        sa.Column(
            "status",
            sa.String(length=10),
            nullable=False,
            server_default=sa.text("'ok'"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
        ),
    )
    # Phase C aggregations are date_trunc('day', created_at) rollups —
    # these four composite indexes cover them.
    op.create_index("idx_usage_events_created", "usage_events", ["created_at"])
    op.create_index(
        "idx_usage_events_model_created", "usage_events", ["model", "created_at"]
    )
    op.create_index(
        "idx_usage_events_user_created", "usage_events", ["user_id", "created_at"]
    )
    op.create_index(
        "idx_usage_events_feature_created", "usage_events", ["feature", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("idx_usage_events_feature_created", table_name="usage_events")
    op.drop_index("idx_usage_events_user_created", table_name="usage_events")
    op.drop_index("idx_usage_events_model_created", table_name="usage_events")
    op.drop_index("idx_usage_events_created", table_name="usage_events")
    op.drop_table("usage_events")
