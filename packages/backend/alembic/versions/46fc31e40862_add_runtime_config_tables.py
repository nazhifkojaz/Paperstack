"""add runtime config tables (llm_models, tier_quotas, app_settings, admin_audit_log)

Backing store for the admin console. The model catalog and tier quotas are
seeded here from the values that were hardcoded in app/services/llm_service.py
and app/core/config.py at the time of writing.

The seed values are **literal copies on purpose**. Importing app.constants.models
here would couple schema history to whatever that module happens to contain at
replay time, so a fresh database replayed a year from now would seed a different
catalog than the one this revision describes. Migrations must be reproducible.

Revision ID: 46fc31e40862
Revises: 3db7defd6d12
Create Date: 2026-08-22
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "46fc31e40862"
down_revision = "3db7defd6d12"
branch_labels = None
depends_on = None


# (model_id, provider, label, description, requires_byok, is_provider_default)
_SEED_MODELS = [
    (
        "deepseek-v4-flash",
        "opencode",
        "DeepSeek V4 Flash",
        "DeepSeek's fast V4 Flash model (default)",
        False,
        True,
    ),
    (
        "deepseek-v4-pro",
        "opencode",
        "DeepSeek V4 Pro",
        "DeepSeek's V4 Pro model",
        False,
        False,
    ),
    ("kimi-k3", "opencode", "Kimi K3", "Moonshot AI's Kimi K3 model", False, False),
    ("glm-5.3", "opencode", "GLM-5.3", "Zhipu AI's GLM-5.3 model", False, False),
    (
        "mimo-v2.5-pro",
        "opencode",
        "MiMo-V2.5-Pro",
        "Xiaomi's MiMo V2.5 Pro model",
        False,
        False,
    ),
    (
        "ox-alpha-free",
        "opencode",
        "Ox Alpha",
        "Ox Alpha preview model (also the automatic fallback)",
        False,
        False,
    ),
    (
        "anthropic/claude-fable-5",
        "openrouter",
        "Claude Fable 5",
        "Anthropic's Claude Fable model through OpenRouter",
        True,
        False,
    ),
    (
        "qwen/qwen3.7-plus",
        "openrouter",
        "Qwen3.7 Plus",
        "Qwen's plus model through OpenRouter",
        True,
        False,
    ),
    (
        "minimax/minimax-m3",
        "openrouter",
        "MiniMax M3",
        "MiniMax's M3 model through OpenRouter",
        True,
        False,
    ),
    (
        "anthropic/claude-opus-4.8",
        "openrouter",
        "Claude Opus 4.8",
        "Anthropic's Claude Opus model through OpenRouter",
        True,
        False,
    ),
    (
        "x-ai/grok-4.3",
        "openrouter",
        "Grok 4.3",
        "xAI's Grok model through OpenRouter",
        True,
        False,
    ),
    (
        "openai/gpt-5.5",
        "openrouter",
        "GPT-5.5",
        "OpenAI's GPT model through OpenRouter",
        True,
        False,
    ),
    (
        "deepseek/deepseek-v4-pro",
        "openrouter",
        "DeepSeek V4 Pro",
        "DeepSeek's V4 Pro model through OpenRouter",
        True,
        False,
    ),
    (
        "deepseek/deepseek-v4-flash",
        "openrouter",
        "DeepSeek V4 Flash",
        "DeepSeek's V4 Flash model through OpenRouter",
        True,
        False,
    ),
    (
        "qwen/qwen3.6-plus",
        "openrouter",
        "Qwen3.6 Plus",
        "Qwen's plus model through OpenRouter",
        True,
        False,
    ),
]

# (tier, feature, daily_limit) — mirrors QUOTA_* / QUOTA_PAID_* defaults.
_SEED_TIER_QUOTAS = [
    ("free", "chat", 50),
    ("free", "explain_paraphrase", 30),
    ("free", "auto_highlight_quick", 5),
    ("free", "auto_highlight_thorough", 3),
    ("free", "summary", 10),
    ("paid", "chat", 500),
    ("paid", "explain_paraphrase", 300),
    ("paid", "auto_highlight_quick", 50),
    ("paid", "auto_highlight_thorough", 30),
    ("paid", "summary", 100),
]


def upgrade() -> None:
    llm_models = op.create_table(
        "llm_models",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("model_id", sa.String(length=128), nullable=False, unique=True),
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column(
            "description", sa.Text(), nullable=False, server_default=sa.text("''")
        ),
        sa.Column(
            "requires_byok",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column(
            "min_tier",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'free'"),
        ),
        sa.Column(
            "sort_order", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column(
            "is_provider_default",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "provider IN ('opencode', 'openrouter')", name="ck_llm_models_provider"
        ),
        sa.CheckConstraint(
            "min_tier IN ('free', 'paid')", name="ck_llm_models_min_tier"
        ),
    )
    op.create_index(
        "idx_llm_models_enabled_sort", "llm_models", ["enabled", "sort_order"]
    )

    tier_quotas = op.create_table(
        "tier_quotas",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("tier", sa.String(length=16), nullable=False),
        sa.Column("feature", sa.String(length=40), nullable=False),
        sa.Column("daily_limit", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("tier", "feature", name="uq_tier_quotas_tier_feature"),
        sa.CheckConstraint("tier IN ('free', 'paid')", name="ck_tier_quotas_tier"),
        sa.CheckConstraint("daily_limit >= -1", name="ck_tier_quotas_daily_limit"),
    )

    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(length=64), primary_key=True),
        sa.Column("value", postgresql.JSONB(), nullable=False),
        sa.Column(
            "updated_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
        ),
    )

    op.create_table(
        "admin_audit_log",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        # SET NULL, not CASCADE: deleting an admin must not erase the record of
        # what they changed.
        sa.Column(
            "actor_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("actor_email", sa.String(length=255), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=40), nullable=False),
        sa.Column("target_id", sa.String(length=128), nullable=True),
        sa.Column("before", postgresql.JSONB(), nullable=True),
        sa.Column("after", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("idx_admin_audit_created", "admin_audit_log", ["created_at"])
    op.create_index("idx_admin_audit_actor", "admin_audit_log", ["actor_user_id"])

    op.bulk_insert(
        llm_models,
        [
            {
                "model_id": model_id,
                "provider": provider,
                "label": label,
                "description": description,
                "requires_byok": requires_byok,
                "enabled": True,
                "min_tier": "free",
                "sort_order": order,
                "is_provider_default": is_default,
            }
            for order, (
                model_id,
                provider,
                label,
                description,
                requires_byok,
                is_default,
            ) in enumerate(_SEED_MODELS)
        ],
    )
    op.bulk_insert(
        tier_quotas,
        [
            {"tier": tier, "feature": feature, "daily_limit": limit}
            for tier, feature, limit in _SEED_TIER_QUOTAS
        ],
    )


def downgrade() -> None:
    op.drop_index("idx_admin_audit_actor", table_name="admin_audit_log")
    op.drop_index("idx_admin_audit_created", table_name="admin_audit_log")
    op.drop_table("admin_audit_log")
    op.drop_table("app_settings")
    op.drop_table("tier_quotas")
    op.drop_index("idx_llm_models_enabled_sort", table_name="llm_models")
    op.drop_table("llm_models")
