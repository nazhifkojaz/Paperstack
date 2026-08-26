"""verified opencode tool-calling seeds; disable kimi-k3

Backfill for the agent chat harness. Revision b1ec931b96c8 seeded the five
metered OpenCode models as supports_tools=false because the subscription's
5-hour usage cap blocked the probe. That cap has reset and the probe has run.

Verified live 2026-08-26 via scripts/smoke_tool_calling.py --provider opencode:
deepseek-v4-flash, deepseek-v4-pro, glm-5.3 and mimo-v2.5-pro each complete the
two-round tool round-trip. They are flagged here so the free-tier default stops
falling through to one-shot RAG.

kimi-k3 is disabled rather than flagged. It answers HTTP 403 {"model":
"kimi-k3"} on every request — plain chat included, not only tool calls — while
an id the provider does not know returns 401 "Model X is not supported". That
is an entitlement gate, not a capability gap, and 403 is outside
_should_fall_back's retry set (llm_service.py), so an enabled kimi-k3 hands
users a hard failure with no fallback. Re-enable it (and re-probe
supports_tools) if the plan starts granting it.

As with b1ec931b96c8, the values below are literal copies on purpose: they are
the smoke script's verdicts as of this revision, not whatever
app.constants.models contains at replay time.

Both statements are id-scoped and no-op on a database whose catalog was never
seeded, so this is safe on a fresh install.

Revision ID: 595c41f9173d
Revises: 74419a78fe2e
Create Date: 2026-08-26 14:12:00.000000

"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "595c41f9173d"
down_revision: Union[str, Sequence[str], None] = "74419a78fe2e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Newly smoke-verified OpenCode models (see module docstring).
_VERIFIED_TOOL_MODELS = (
    "deepseek-v4-flash",
    "deepseek-v4-pro",
    "glm-5.3",
    "mimo-v2.5-pro",
)

_DENIED_MODEL = "kimi-k3"


def _id_list(models: Sequence[str]) -> str:
    return ", ".join(f"'{m}'" for m in models)


def upgrade() -> None:
    op.execute(
        "UPDATE llm_models SET supports_tools = true WHERE model_id IN ({})".format(
            _id_list(_VERIFIED_TOOL_MODELS)
        )
    )
    op.execute(
        f"UPDATE llm_models SET enabled = false WHERE model_id = '{_DENIED_MODEL}'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE llm_models SET supports_tools = false WHERE model_id IN ({})".format(
            _id_list(_VERIFIED_TOOL_MODELS)
        )
    )
    op.execute(
        f"UPDATE llm_models SET enabled = true WHERE model_id = '{_DENIED_MODEL}'"
    )
