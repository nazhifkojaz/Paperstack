"""paper models + credit quota

One migration for the whole `feat/paper-models-credit-quota` PR, in two parts.

**Phase A — branded models.** The OpenCode catalog collapses from five metered
model ids to three branded ones: `paper-fast`, `paper-balanced`, `paper-smart`.
A new `llm_models.upstream_model` carries the mapping, so an admin can re-point
PaperSmart at a different provider model without touching a single user
preference. `llm_models.credit_multiplier` prices each model against the credit
budget Phase B introduces. `usage_events.model_alias` records which branded id
served a call, while `usage_events.model` keeps meaning the upstream id that was
actually sent — once a Paper* model is re-pointable, "what did PaperSmart cost
us" and "what did glm-5.3 cost us" are different questions.

**Phase B — credit quota.** Not in this revision yet; see the marked slot in
``upgrade``.

The old OpenCode rows are deleted rather than relabelled: a Paper* alias is a
different thing from the raw provider model it currently points at, and keeping
both would leave the raw ids selectable. Preferences pointing at the three
mapped ids are remapped so users keep the model they chose; preferences on the
two dropped models (`mimo-v2.5-pro`, `ox-alpha-free`) are nulled and self-heal
to the provider default on the next request.

`ox-alpha-free` leaves the catalog but survives as `OPENCODE_FALLBACK_MODEL` —
the retry target needs no catalog row, and calls that land on it charge at the
default 1.0x multiplier.

As with every catalog migration here, the seed values below are literal copies
on purpose: they are what this revision describes, not whatever
`app.constants.models` happens to contain at replay time.

Revision ID: dc312f72ec36
Revises: 595c41f9173d
Create Date: 2026-08-27 09:40:00.000000

"""

from decimal import Decimal
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "dc312f72ec36"
down_revision: Union[str, Sequence[str], None] = "595c41f9173d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# (model_id, upstream_model, label, description, credit_multiplier, sort_order)
# All three are min_tier='free' and supports_tools=true: tier differentiation is
# budget size, and the multipliers make the heavier models self-limiting.
_PAPER_MODELS = [
    (
        "paper-fast",
        "deepseek-v4-flash",
        "PaperFast",
        "Fastest responses, lightest on your credits",
        "1.0",
        0,
    ),
    (
        "paper-balanced",
        "deepseek-v4-pro",
        "PaperBalanced",
        "Balanced quality and cost, 2x credits",
        "2.0",
        1,
    ),
    (
        "paper-smart",
        "glm-5.3",
        "PaperSmart",
        "Deepest reasoning, 3x credit cost",
        "3.0",
        2,
    ),
]

_DEFAULT_MODEL = "paper-fast"

# Old id -> Paper* id, for user_llm_preferences. Ids not listed here
# (mimo-v2.5-pro, ox-alpha-free, the retired kimi-k3) are nulled instead.
_PREFERENCE_REMAP = {
    "deepseek-v4-flash": "paper-fast",
    "deepseek-v4-pro": "paper-balanced",
    "glm-5.3": "paper-smart",
}

_PREFERENCE_COLUMNS = ("conversation_model", "analysis_model")


def upgrade() -> None:
    # --- Phase A: schema ---------------------------------------------------
    op.add_column(
        "llm_models", sa.Column("upstream_model", sa.String(length=128), nullable=True)
    )
    op.add_column(
        "llm_models",
        sa.Column(
            "credit_multiplier",
            sa.Numeric(6, 2),
            nullable=False,
            server_default="1.0",
        ),
    )
    op.create_check_constraint(
        "ck_llm_models_credit_multiplier", "llm_models", "credit_multiplier > 0"
    )
    op.add_column("usage_events", sa.Column("model_alias", sa.Text(), nullable=True))

    # --- Phase A: catalog --------------------------------------------------
    # Every OpenCode row goes, including any an admin added: the app-key
    # catalog is now exactly the three branded models. BYOK/OpenRouter rows
    # are untouched.
    op.execute("DELETE FROM llm_models WHERE provider = 'opencode'")
    for (
        model_id,
        upstream,
        label,
        description,
        multiplier,
        order,
    ) in _PAPER_MODELS:
        op.execute(
            sa.text(
                """
                INSERT INTO llm_models (
                    model_id, upstream_model, provider, label, description,
                    requires_byok, enabled, min_tier, sort_order,
                    is_provider_default, supports_tools, credit_multiplier
                ) VALUES (
                    :model_id, :upstream, 'opencode', :label, :description,
                    false, true, 'free', :sort_order,
                    :is_default, true, :multiplier
                )
                """
            ).bindparams(
                model_id=model_id,
                upstream=upstream,
                label=label,
                description=description,
                sort_order=order,
                is_default=(model_id == _DEFAULT_MODEL),
                multiplier=Decimal(multiplier),
            )
        )

    # --- Phase A: user preferences ----------------------------------------
    for column in _PREFERENCE_COLUMNS:
        for old_id, new_id in _PREFERENCE_REMAP.items():
            op.execute(
                sa.text(
                    f"UPDATE user_llm_preferences SET {column} = :new_id "
                    f"WHERE {column} = :old_id"
                ).bindparams(new_id=new_id, old_id=old_id)
            )
        # Anything else that pointed at an OpenCode model is now dangling.
        # Null resolves to the provider default on the user's next request.
        op.execute(
            sa.text(
                f"UPDATE user_llm_preferences SET {column} = NULL "
                f"WHERE {column} IS NOT NULL "
                f"AND {column} NOT IN (SELECT model_id FROM llm_models)"
            )
        )

    # --- Phase B: credit quota --------------------------------------------
    # SLOT FOR PHASE B (task B1), to be added in this same revision:
    #   * user_usage_quotas.credit_balance_millis (BigInteger NOT NULL,
    #     server_default = the free-tier seed in millicredits)
    #   * tier_quotas: insert ('free','daily_credits',200) and
    #     ('paid','daily_credits',2000); delete the five per-feature rows
    #   * the five *_remaining columns stay in place but go dead; they are
    #     dropped in a separate follow-up migration after the deploy is
    #     verified
    # Add the matching teardown to downgrade() at the marked slot there.


def downgrade() -> None:
    # --- Phase B: credit quota --------------------------------------------
    # SLOT FOR PHASE B: reverse of the block marked in upgrade().

    # --- Phase A ----------------------------------------------------------
    # Preferences are not un-remapped: the reverse mapping would be wrong for
    # anyone who picked a Paper* model after the upgrade, and null self-heals.
    for column in _PREFERENCE_COLUMNS:
        op.execute(
            f"UPDATE user_llm_preferences SET {column} = NULL "
            f"WHERE {column} LIKE 'paper-%'"
        )

    op.execute("DELETE FROM llm_models WHERE provider = 'opencode'")
    for order, (model_id, label, description) in enumerate(
        [
            (
                "deepseek-v4-flash",
                "DeepSeek V4 Flash",
                "DeepSeek's fast V4 Flash model (default)",
            ),
            ("deepseek-v4-pro", "DeepSeek V4 Pro", "DeepSeek's V4 Pro model"),
            ("glm-5.3", "GLM-5.3", "Zhipu AI's GLM-5.3 model"),
            ("mimo-v2.5-pro", "MiMo-V2.5-Pro", "Xiaomi's MiMo V2.5 Pro model"),
            (
                "ox-alpha-free",
                "Ox Alpha",
                "Ox Alpha preview model (also the automatic fallback)",
            ),
        ]
    ):
        op.execute(
            sa.text(
                """
                INSERT INTO llm_models (
                    model_id, provider, label, description, requires_byok,
                    enabled, min_tier, sort_order, is_provider_default,
                    supports_tools
                ) VALUES (
                    :model_id, 'opencode', :label, :description, false,
                    true, 'free', :sort_order, :is_default, true
                )
                """
            ).bindparams(
                model_id=model_id,
                label=label,
                description=description,
                sort_order=order,
                is_default=(model_id == "deepseek-v4-flash"),
            )
        )

    op.drop_column("usage_events", "model_alias")
    op.drop_constraint("ck_llm_models_credit_multiplier", "llm_models")
    op.drop_column("llm_models", "credit_multiplier")
    op.drop_column("llm_models", "upstream_model")
