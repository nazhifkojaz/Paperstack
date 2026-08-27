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

**Phase B — credit quota.** The five per-feature daily counters collapse into
one pool: `user_usage_quotas.credit_balance_millis` holds today's balance in
millicredits (1 credit = 1,000 weighted tokens, so a millicredit is one
weighted token and all the arithmetic stays integer), and `tier_quotas` swaps
its five per-feature rows for a single `daily_credits` budget per tier. The old
`*_remaining` columns are left standing but dead — dropping them in the same
forward-only migration that replaces them would make a code rollback lossy, so
a follow-up revision does it once this deploy is verified.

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

# Daily credit budgets, in whole credits (1 credit = 1,000 weighted tokens).
# Both are tunable from /admin -> Tiers after deploy; these are only the seed.
_FREE_DAILY_CREDITS = 200
_PAID_DAILY_CREDITS = 2000

# Old id -> Paper* id, for user_llm_preferences. Ids not listed here
# (mimo-v2.5-pro, ox-alpha-free, the retired kimi-k3) are nulled instead.
_PREFERENCE_REMAP = {
    "deepseek-v4-flash": "paper-fast",
    "deepseek-v4-pro": "paper-balanced",
    "glm-5.3": "paper-smart",
}

# OpenCode ids that leave the catalog without a Paper* successor. The live
# catalog is read at upgrade time as well, to catch rows an admin added; this
# list covers the installs whose llm_models table was never seeded, where
# config_service serves the built-in catalog instead.
_RETIRED_OPENCODE_MODELS = ("mimo-v2.5-pro", "ox-alpha-free", "kimi-k3")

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
    # Read the ids before deleting them: what a preference is dangling
    # *against* is only knowable while the rows are still there.
    retired_opencode = {
        row[0]
        for row in op.get_bind().execute(
            sa.text("SELECT model_id FROM llm_models WHERE provider = 'opencode'")
        )
    }
    retired_opencode.update(_RETIRED_OPENCODE_MODELS)
    retired_opencode.difference_update(_PREFERENCE_REMAP)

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
        # Anything else that pointed at a retired OpenCode model is now
        # dangling. Null resolves to the provider default on the user's next
        # request.
        #
        # Scoped to those ids rather than "not in llm_models": a preference
        # can name a model with no catalog row and still be valid. An install
        # whose llm_models table is empty is served the built-in catalog, and
        # app/constants/models.py documents the OpenRouter `:free` slug as
        # deliberately not a row — "not in the catalog" would null both, on a
        # key the user pays for themselves.
        for old_id in sorted(retired_opencode):
            op.execute(
                sa.text(
                    f"UPDATE user_llm_preferences SET {column} = NULL "
                    f"WHERE {column} = :old_id"
                ).bindparams(old_id=old_id)
            )

    # --- Phase B: credit quota --------------------------------------------
    # One pool replaces the five per-feature counters. The old columns are
    # deliberately left in place: dropping them in the same forward-only
    # migration that introduces their replacement leaves no way to roll the
    # code back without losing data. A follow-up migration drops them once
    # this deploy is verified.
    op.add_column(
        "user_usage_quotas",
        sa.Column(
            "credit_balance_millis",
            sa.BigInteger(),
            nullable=False,
            server_default=str(_FREE_DAILY_CREDITS * 1000),
        ),
    )

    # The server_default above back-fills every existing row with the *free*
    # seed. Left at that, a paid user who had already used the app that day
    # would sit at 200 of their 2000 credits until the next UTC rollover:
    # both reset paths key on `reset_at < today`, so nothing tops the row up
    # while it is dated today.
    #
    # Backdating reset_at marks every row stale instead, so the ordinary reset
    # path seeds each user from their own tier's budget the first time they
    # touch it — no join against users here, and no wrong number in between.
    op.execute("UPDATE user_usage_quotas SET reset_at = DATE '1970-01-01'")

    # The five per-feature allowances are meaningless in credits — a request
    # count does not convert into a weighted-token budget — so they go rather
    # than being rescaled into a number nobody chose.
    op.execute(
        sa.text(
            "DELETE FROM tier_quotas WHERE feature IN "
            "('chat', 'explain_paraphrase', 'auto_highlight_quick', "
            "'auto_highlight_thorough', 'summary')"
        )
    )
    for tier, credits in (
        ("free", _FREE_DAILY_CREDITS),
        ("paid", _PAID_DAILY_CREDITS),
    ):
        op.execute(
            sa.text(
                """
                INSERT INTO tier_quotas (tier, feature, daily_limit)
                VALUES (:tier, 'daily_credits', :daily_limit)
                ON CONFLICT ON CONSTRAINT uq_tier_quotas_tier_feature
                DO UPDATE SET daily_limit = EXCLUDED.daily_limit
                """
            ).bindparams(tier=tier, daily_limit=credits)
        )


def downgrade() -> None:
    # --- Phase B: credit quota --------------------------------------------
    # The per-feature rows are not restored: their pre-upgrade values are
    # unrecoverable, and an empty tier_quotas falls back to the QUOTA_* env
    # defaults — which is what an unseeded install serves anyway.
    op.execute("DELETE FROM tier_quotas WHERE feature = 'daily_credits'")
    op.drop_column("user_usage_quotas", "credit_balance_millis")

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
