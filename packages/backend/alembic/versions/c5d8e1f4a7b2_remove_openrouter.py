"""remove OpenRouter

The app no longer uses OpenRouter: embeddings and models come from OpenCode, and
there is no reranker.

* Picks of an OpenRouter model go back to the Paperstack default.
* The OpenRouter keys that people stored are deleted, because nothing reads them
  any more. A downgrade can't bring them back.
* Rows for ``deepseek-v4-flash``, which OpenCode Go dropped, move to its successor.

``usage_events`` keeps its OpenRouter rows: they say what happened.

Revision ID: c5d8e1f4a7b2
Revises: b7e2c4f1a935
Create Date: 2026-12-30 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c5d8e1f4a7b2"
down_revision: str | Sequence[str] | None = "b7e2c4f1a935"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PICKS = ("conversation", "analysis")
_SETTINGS = (
    "RERANKER_POOL_K",
    "COLLECTION_RERANK_PER_PDF_CAP",
    "OPENROUTER_REASONING_ENABLED",
    "OPENROUTER_REASONING_EFFORT",
)


def _allow(sources: str, key_providers: str) -> None:
    for pick in _PICKS:
        name = f"ck_user_llm_preferences_{pick}_source"
        op.drop_constraint(name, "user_llm_preferences", type_="check")
        op.create_check_constraint(
            name, "user_llm_preferences", f"{pick}_source IN ({sources})"
        )
    name = "ck_user_api_keys_provider"
    op.drop_constraint(name, "user_api_keys", type_="check")
    op.create_check_constraint(name, "user_api_keys", f"provider IN ({key_providers})")


def upgrade() -> None:
    for pick in _PICKS:
        op.execute(
            f"UPDATE user_llm_preferences SET {pick}_source = 'paperstack', "
            f"{pick}_model = NULL WHERE {pick}_source = 'openrouter'"
        )
    op.execute("DELETE FROM user_api_keys WHERE provider = 'openrouter'")
    _allow("'paperstack', 'opencode-go', 'opencode-zen'", "'opencode'")

    for column in ("upstream_model", "fallback_model"):
        op.execute(
            f"UPDATE llm_models SET {column} = 'deepseek-v4.1-flash' "
            f"WHERE {column} = 'deepseek-v4-flash'"
        )
    settings = ", ".join(f"'{key}'" for key in _SETTINGS)
    op.execute(f"DELETE FROM app_settings WHERE key IN ({settings})")
    op.drop_table("openrouter_usage_cache")


def downgrade() -> None:
    op.create_table(
        "openrouter_usage_cache",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "request_count_today", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "day_started_at",
            sa.Date(),
            nullable=False,
            server_default=sa.text("(now() AT TIME ZONE 'UTC')::date"),
        ),
        sa.Column("last_request_at", sa.DateTime(timezone=True)),
        sa.Column("last_key_response", postgresql.JSONB()),
        sa.Column("last_key_fetched_at", sa.DateTime(timezone=True)),
    )
    op.execute("INSERT INTO openrouter_usage_cache (id) VALUES (1)")
    _allow(
        "'paperstack', 'openrouter', 'opencode-go', 'opencode-zen'",
        "'openrouter', 'opencode'",
    )
