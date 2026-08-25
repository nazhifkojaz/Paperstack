"""add supports_tools to llm_models

Catalog capability flag for the agent chat harness: which models speak native
OpenAI-compatible tool calling. False keeps a model on the one-shot RAG path.

The backfill values are literal copies on purpose (same rule as the original
seed migration): they are the smoke script's verified verdicts as of this
revision, not whatever app.constants.models contains at replay time.

Verified live 2026-08-25 via scripts/smoke_tool_calling.py. The five metered
OpenCode models were NOT verified (the subscription's 5-hour usage cap blocked
the probe), so they stay false — flipping them is a one-line UPDATE after a
re-run, and the admin console toggle needs no migration at all.

Revision ID: b1ec931b96c8
Revises: 79ab50ac651b
Create Date: 2026-08-25 02:04:43.173381

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b1ec931b96c8"
down_revision: Union[str, Sequence[str], None] = "79ab50ac651b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Smoke-verified tool-calling models (see module docstring).
_VERIFIED_TOOL_MODELS = (
    "ox-alpha-free",
    "anthropic/claude-fable-5",
    "qwen/qwen3.7-plus",
    "minimax/minimax-m3",
    "anthropic/claude-opus-4.8",
    "x-ai/grok-4.3",
    "openai/gpt-5.5",
    "deepseek/deepseek-v4-pro",
    "deepseek/deepseek-v4-flash",
)


def upgrade() -> None:
    op.add_column(
        "llm_models",
        sa.Column(
            "supports_tools",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.execute(
        "UPDATE llm_models SET supports_tools = true WHERE model_id IN ({})".format(
            ", ".join(f"'{m}'" for m in _VERIFIED_TOOL_MODELS)
        )
    )


def downgrade() -> None:
    op.drop_column("llm_models", "supports_tools")
