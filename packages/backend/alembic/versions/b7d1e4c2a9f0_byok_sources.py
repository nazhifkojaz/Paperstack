"""BYOK sources: any model, from OpenRouter or OpenCode

Bring-your-own-key stops being one global switch over an admin-curated
OpenRouter list. A preference now names who pays as well as which model:

* ``user_llm_preferences.{conversation,analysis}_source`` is ``paperstack``
  (our keys, the daily credits), ``openrouter``, ``opencode-go`` or
  ``opencode-zen``. A non-Paperstack source must name its model; a Paperstack
  one may leave it null, meaning the app-key default. ``openrouter_key_mode``
  goes: the source of each pick replaces it.
* ``user_api_keys`` accepts ``opencode`` beside ``openrouter``, and records the
  OpenCode plans the key was found to reach (``go``, ``zen``) and when the key
  was last verified. Keys for any other provider are deleted: the app stopped
  reading them when it went OpenRouter-only.
* ``unsupported_upstream_models`` holds the models a provider refused to serve
  over ``/chat/completions`` (``ModelProtocolUnsupported``), learned from the
  first refusal so every picker can flag them.
* ``llm_models`` loses its BYOK rows and ``requires_byok``: the catalog is the
  Paperstack models only.

Existing BYOK users keep their models. Before the curated rows go, every
preference held under ``openrouter_key_mode = 'byok'`` is rewritten as an
explicit OpenRouter pick, a null model becoming the OpenRouter default that
user was being served. A BYOK user who had picked a Paperstack model was being
sent that alias on their OpenRouter key, which never worked; they move to the
Paperstack source, which does.

Revision ID: b7d1e4c2a9f0
Revises: a3c5e7f9b1d2
Create Date: 2026-10-11 14:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "b7d1e4c2a9f0"
down_revision: Union[str, Sequence[str], None] = "a3c5e7f9b1d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SOURCES = "('paperstack', 'openrouter', 'opencode-go', 'opencode-zen')"
# What a BYOK user with no model preference was served before this migration
# when no OpenRouter row was flagged default (constants.models, now removed).
LEGACY_OPENROUTER_DEFAULT = "nvidia/nemotron-3-super-120b-a12b:free"

# The built-in OpenRouter rows as they stood before this migration, restored
# by downgrade so the app it returns to has a BYOK catalog to offer.
LEGACY_OPENROUTER_ROWS = [
    (
        "anthropic/claude-fable-5",
        "Claude Fable 5",
        "Anthropic's Claude Fable model through OpenRouter",
        True,
    ),
    ("qwen/qwen3.7-plus", "Qwen3.7 Plus", "Qwen's plus model through OpenRouter", True),
    ("minimax/minimax-m3", "MiniMax M3", "MiniMax's M3 model through OpenRouter", True),
    (
        "anthropic/claude-opus-4.8",
        "Claude Opus 4.8",
        "Anthropic's Claude Opus model through OpenRouter",
        True,
    ),
    ("x-ai/grok-4.3", "Grok 4.3", "xAI's Grok model through OpenRouter", True),
    ("openai/gpt-5.5", "GPT-5.5", "OpenAI's GPT model through OpenRouter", True),
    (
        "deepseek/deepseek-v4-pro",
        "DeepSeek V4 Pro",
        "DeepSeek's V4 Pro model through OpenRouter",
        True,
    ),
    (
        "deepseek/deepseek-v4-flash",
        "DeepSeek V4 Flash",
        "DeepSeek's V4 Flash model through OpenRouter",
        True,
    ),
    (
        "qwen/qwen3.6-plus",
        "Qwen3.6 Plus",
        "Qwen's plus model through OpenRouter",
        False,
    ),
]


def _source_checks() -> list[tuple[str, str]]:
    checks = []
    for field in ("conversation", "analysis"):
        checks.append(
            (f"ck_user_llm_preferences_{field}_source", f"{field}_source IN {SOURCES}")
        )
        # A key of your own pays for a model you named; only the Paperstack
        # source has a default to fall back on.
        checks.append(
            (
                f"ck_user_llm_preferences_{field}_model",
                f"{field}_source = 'paperstack' OR {field}_model IS NOT NULL",
            )
        )
    return checks


def upgrade() -> None:
    bind = op.get_bind()

    # 1. Sources, backfilled from the global switch before it goes.
    for field in ("conversation", "analysis"):
        op.add_column(
            "user_llm_preferences",
            sa.Column(
                f"{field}_source",
                sa.String(length=20),
                nullable=False,
                server_default="paperstack",
            ),
        )

    flagged = bind.execute(
        sa.text(
            "SELECT model_id FROM llm_models "
            "WHERE provider = 'openrouter' AND is_provider_default LIMIT 1"
        )
    ).scalar()
    openrouter_default = flagged or LEGACY_OPENROUTER_DEFAULT

    for field in ("conversation", "analysis"):
        model = f"{field}_model"
        source = f"{field}_source"
        # A Paperstack model held in BYOK mode: move it to the source that can
        # actually serve it.
        bind.execute(
            sa.text(
                f"UPDATE user_llm_preferences SET {source} = 'paperstack' "
                f"WHERE openrouter_key_mode = 'byok' AND {model} IN "
                "(SELECT model_id FROM llm_models WHERE provider IN ('opencode', 'anthropic'))"
            )
        )
        bind.execute(
            sa.text(
                f"UPDATE user_llm_preferences "
                f"SET {source} = 'openrouter', {model} = COALESCE({model}, :d) "
                f"WHERE openrouter_key_mode = 'byok' AND ({model} IS NULL OR {model} NOT IN "
                "(SELECT model_id FROM llm_models WHERE provider IN ('opencode', 'anthropic')))"
            ).bindparams(d=openrouter_default)
        )
        # App mode can't hold a BYOK id (the API refused it), but a row edited
        # by hand could: it would point at a model that no longer exists.
        bind.execute(
            sa.text(
                f"UPDATE user_llm_preferences SET {model} = NULL "
                f"WHERE openrouter_key_mode = 'app' AND {model} IN "
                "(SELECT model_id FROM llm_models WHERE provider = 'openrouter')"
            )
        )

    for name, condition in _source_checks():
        op.create_check_constraint(name, "user_llm_preferences", condition)
    op.drop_column("user_llm_preferences", "openrouter_key_mode")

    # 2. Keys: OpenCode beside OpenRouter, with what the key was found to reach.
    op.add_column(
        "user_api_keys",
        sa.Column("plans", postgresql.ARRAY(sa.String(length=20)), nullable=True),
    )
    op.add_column(
        "user_api_keys",
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Keys for providers the app stopped supporting (Gemini and friends,
    # retired in 66ce075) have been unreadable ever since: nothing routes to
    # them. They are deleted rather than left to fail the CHECK below, which
    # would otherwise stop this migration on any database that still has one.
    op.execute(
        "DELETE FROM user_api_keys WHERE provider NOT IN ('openrouter', 'opencode')"
    )
    op.create_check_constraint(
        "ck_user_api_keys_provider",
        "user_api_keys",
        "provider IN ('openrouter', 'opencode')",
    )

    # 3. Models a provider refused over /chat/completions, learned per source.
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

    # 4. The catalog becomes the Paperstack models only.
    op.execute("DELETE FROM llm_models WHERE provider = 'openrouter'")
    op.drop_constraint("ck_llm_models_provider", "llm_models", type_="check")
    op.create_check_constraint(
        "ck_llm_models_provider",
        "llm_models",
        "provider IN ('opencode', 'anthropic')",
    )
    op.drop_column("llm_models", "requires_byok")


def downgrade() -> None:
    bind = op.get_bind()
    # Refuse rather than delete people's keys: whether to drop them is a
    # decision for whoever is rolling back, made with the SQL below.
    has_opencode = bind.execute(
        sa.text("SELECT 1 FROM user_api_keys WHERE provider = 'opencode' LIMIT 1")
    ).first()
    if has_opencode:
        raise RuntimeError(
            "user_api_keys holds OpenCode keys, which the previous schema can't "
            "represent. Delete them first: "
            "DELETE FROM user_api_keys WHERE provider = 'opencode'"
        )

    op.add_column(
        "llm_models",
        sa.Column(
            "requires_byok",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.drop_constraint("ck_llm_models_provider", "llm_models", type_="check")
    op.create_check_constraint(
        "ck_llm_models_provider",
        "llm_models",
        "provider IN ('opencode', 'openrouter', 'anthropic')",
    )
    max_order = bind.execute(
        sa.text("SELECT COALESCE(MAX(sort_order), -1) FROM llm_models")
    ).scalar()
    for offset, (model_id, label, description, tools) in enumerate(
        LEGACY_OPENROUTER_ROWS, start=1
    ):
        bind.execute(
            sa.text(
                "INSERT INTO llm_models (model_id, provider, label, description, "
                "requires_byok, supports_tools, sort_order) "
                "VALUES (:id, 'openrouter', :label, :description, true, :tools, :order) "
                "ON CONFLICT (model_id) DO NOTHING"
            ).bindparams(
                id=model_id,
                label=label,
                description=description,
                tools=tools,
                order=max_order + offset,
            )
        )

    op.drop_table("unsupported_upstream_models")
    op.drop_constraint("ck_user_api_keys_provider", "user_api_keys", type_="check")
    op.drop_column("user_api_keys", "verified_at")
    op.drop_column("user_api_keys", "plans")

    op.add_column(
        "user_llm_preferences",
        sa.Column(
            "openrouter_key_mode",
            sa.String(length=10),
            nullable=False,
            server_default="app",
        ),
    )
    bind.execute(
        sa.text(
            "UPDATE user_llm_preferences SET openrouter_key_mode = 'byok' "
            "WHERE conversation_source = 'openrouter' OR analysis_source = 'openrouter'"
        )
    )
    # Before the updates below: an OpenCode pick cleared to null would break
    # "a key of your own names its model".
    for name, _ in _source_checks():
        op.drop_constraint(name, "user_llm_preferences", type_="check")
    # OpenCode picks have no equivalent in the old schema: back to the default.
    for field in ("conversation", "analysis"):
        bind.execute(
            sa.text(
                f"UPDATE user_llm_preferences SET {field}_model = NULL "
                f"WHERE {field}_source IN ('opencode-go', 'opencode-zen')"
            )
        )
    op.drop_column("user_llm_preferences", "analysis_source")
    op.drop_column("user_llm_preferences", "conversation_source")
