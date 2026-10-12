"""OpenCode models: remember the wire format each speaks, not just refusals

The app now speaks Anthropic Messages and OpenAI Responses to OpenCode as well
as Chat Completions, so "refused over /chat/completions" stops meaning
"unusable": claude-haiku-5-5 is refused on chat and served on Messages.
``unsupported_upstream_models`` gives way to ``upstream_model_formats``, which
records the format a model answers in when it isn't chat, or ``none`` when it
answers in none of the three.

The six Go models seeded by ``4036078cdc9c`` move to the formats they were
probed answering in on 2026-10-12. Any other learned row is dropped rather than
carried as ``none``: it only says chat was refused, and with no row the model
is tried on chat, refused, detected and retried on first use, with no error
shown. Carried as ``none`` it would be locked in every picker with nothing to
ever check it again.

Revision ID: f6b62594bc8e
Revises: 4036078cdc9c
Create Date: 2026-10-12 10:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f6b62594bc8e"
down_revision: Union[str, Sequence[str], None] = "4036078cdc9c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PROBED_GO_FORMATS = (
    ("claude-haiku-5-5", "messages"),
    ("minimax-m2.7", "messages"),
    ("gpt-5.6-luna", "responses"),
    ("gpt-6-luna", "responses"),
    ("grok-4.6", "responses"),
    ("grok-4.7", "responses"),
)


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            name,
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        )
        for name in ("detected_at", "last_seen_at")
    ]


def upgrade() -> None:
    op.create_table(
        "upstream_model_formats",
        sa.Column("source", sa.String(length=20), primary_key=True),
        sa.Column("model_id", sa.String(length=128), primary_key=True),
        sa.Column("format", sa.String(length=12), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "format IN ('chat', 'messages', 'responses', 'none')",
            name="ck_upstream_model_formats_format",
        ),
    )
    for model_id, fmt in PROBED_GO_FORMATS:
        op.execute(
            sa.text(
                "INSERT INTO upstream_model_formats (source, model_id, format) "
                "VALUES ('opencode-go', :model_id, :fmt)"
            ).bindparams(model_id=model_id, fmt=fmt)
        )
    op.drop_table("unsupported_upstream_models")


def downgrade() -> None:
    op.create_table(
        "unsupported_upstream_models",
        sa.Column("source", sa.String(length=20), primary_key=True),
        sa.Column("model_id", sa.String(length=128), primary_key=True),
        sa.Column("reason", sa.String(length=40), nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    # The app it returns to speaks chat only: anything not on chat is refused.
    op.execute(
        "INSERT INTO unsupported_upstream_models (source, model_id, reason) "
        "SELECT source, model_id, 'protocol_unsupported' "
        "FROM upstream_model_formats WHERE format <> 'chat'"
    )
    op.drop_table("upstream_model_formats")
