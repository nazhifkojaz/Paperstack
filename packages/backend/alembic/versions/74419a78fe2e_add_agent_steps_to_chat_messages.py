"""add agent_steps to chat_messages

Persisted agent activity trace for the agentic chat harness: the per-step
records (tool_call / tool_result / grounding_nudge / budget_exhausted) shown
in the frontend activity trace on reload. Null = one-shot message (pre-agent
or non-tool model).

Revision ID: 74419a78fe2e
Revises: b1ec931b96c8
Create Date: 2026-08-25 02:38:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "74419a78fe2e"
down_revision: Union[str, Sequence[str], None] = "b1ec931b96c8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "chat_messages",
        sa.Column("agent_steps", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("chat_messages", "agent_steps")
