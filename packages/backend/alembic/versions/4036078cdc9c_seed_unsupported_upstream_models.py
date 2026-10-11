"""Seed the OpenCode Go models known to refuse /chat/completions

``unsupported_upstream_models`` is learned from the first
``ModelProtocolUnsupported`` refusal, which means the first user to pick one
of these models gets a failed request before every picker flags it. These six
were probed on our Go key on 2026-10-11 and are recorded up front instead.
Each was refused on a real request, one-shot and streamed; an empty request
is refused the same way before its messages are read, which is how all of
Go's list was swept for free.

The list is what the probe found, not what OpenCode's docs say: the Go docs
put twelve models on other endpoints, but minimax-m3, the Qwen 3.7/3.8 models
and the Muse Spark models pass the protocol check. grok-4.5 passes it too and
then answers "Model is unavailable", which isn't a protocol refusal and isn't
seeded. Zen isn't seeded either; our key has no Zen balance to probe it with,
so Zen refusals are still learned on first use.

"Allow again" in /admin clears a seeded row like any learned one, and a row
already learned is left as it is.

Revision ID: 4036078cdc9c
Revises: b7d1e4c2a9f0
Create Date: 2026-10-11 21:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "4036078cdc9c"
down_revision: Union[str, Sequence[str], None] = "b7d1e4c2a9f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SOURCE = "opencode-go"
REFUSED_MODELS = (
    "claude-haiku-5-5",
    "gpt-5.6-luna",
    "gpt-6-luna",
    "grok-4.6",
    "grok-4.7",
    "minimax-m2.7",
)


def upgrade() -> None:
    for model_id in REFUSED_MODELS:
        op.execute(
            sa.text(
                "INSERT INTO unsupported_upstream_models (source, model_id, reason) "
                "VALUES (:source, :model_id, 'protocol_unsupported') "
                "ON CONFLICT (source, model_id) DO NOTHING"
            ).bindparams(source=SOURCE, model_id=model_id)
        )


def downgrade() -> None:
    # A refusal learned before this migration goes too; it is learned again on
    # the next request that hits it.
    op.execute(
        sa.text(
            "DELETE FROM unsupported_upstream_models "
            "WHERE source = :source AND model_id IN :model_ids"
        ).bindparams(
            sa.bindparam("model_ids", expanding=True),
            source=SOURCE,
            model_ids=list(REFUSED_MODELS),
        )
    )
