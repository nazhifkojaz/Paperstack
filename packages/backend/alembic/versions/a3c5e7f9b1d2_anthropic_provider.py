"""anthropic provider and per-model fallback

Lets an app-key catalog row be served by Claude, funded by the Max plan's
monthly API credits, and gives every app-key row an OpenCode model to fall back
to when its own provider can't answer.

Two changes to ``llm_models``:

* ``ck_llm_models_provider`` admits ``'anthropic'``. Like ``'opencode'`` it is
  served on our key (``requires_byok`` stays false); together they form the
  app-key pool that defaults and preferences are resolved against.
* ``fallback_model`` names the OpenCode upstream to retry on. Null keeps the
  old behaviour: ``settings.OPENCODE_FALLBACK_MODEL``. It exists because the
  Claude pool runs dry at month end and can stay dry for days — a re-pointed
  PaperSmart should land on the model it used to be, not on the free fallback.

No rows are re-pointed here. Moving PaperFast/PaperSmart onto Claude is an
/admin edit made after ANTHROPIC_API_KEY is on the box and the smoke script has
passed, which keeps this deploy behaviour-neutral.

Revision ID: a3c5e7f9b1d2
Revises: 7c1a4b9e2d05
Create Date: 2026-10-10 18:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a3c5e7f9b1d2"
down_revision: Union[str, Sequence[str], None] = "7c1a4b9e2d05"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_llm_models_provider", "llm_models", type_="check")
    op.create_check_constraint(
        "ck_llm_models_provider",
        "llm_models",
        "provider IN ('opencode', 'openrouter', 'anthropic')",
    )
    op.add_column(
        "llm_models",
        sa.Column("fallback_model", sa.String(length=128), nullable=True),
    )


def downgrade() -> None:
    # Refuse rather than silently re-point: which OpenCode model an anthropic
    # row should become is a product decision, made in /admin.
    has_anthropic = (
        op.get_bind()
        .execute(
            sa.text("SELECT 1 FROM llm_models WHERE provider = 'anthropic' LIMIT 1")
        )
        .first()
    )
    if has_anthropic:
        raise RuntimeError(
            "llm_models still has provider='anthropic' rows; re-point them to "
            "opencode in /admin before downgrading"
        )
    op.drop_column("llm_models", "fallback_model")
    op.drop_constraint("ck_llm_models_provider", "llm_models", type_="check")
    op.create_check_constraint(
        "ck_llm_models_provider",
        "llm_models",
        "provider IN ('opencode', 'openrouter')",
    )
