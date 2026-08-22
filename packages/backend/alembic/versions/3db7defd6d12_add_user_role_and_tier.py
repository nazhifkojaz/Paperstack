"""add role and tier to users

Adds the two orthogonal user-level columns:

* ``role``  — 'user' | 'admin', gates the /admin console.
* ``tier``  — 'free' | 'paid', governs daily in-house quotas.

Both are additive with server defaults, so existing rows backfill to
('user', 'free') without a table rewrite and without an application outage.
The first admin is bootstrapped from the ADMIN_EMAILS env var at login rather
than seeded here, so no personal identifier is baked into migration history.

Revision ID: 3db7defd6d12
Revises: f7a1b2c3d4e5
Create Date: 2026-08-22
"""

from alembic import op
import sqlalchemy as sa


revision = "3db7defd6d12"
down_revision = "f7a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "role",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'user'"),
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "tier",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'free'"),
        ),
    )
    op.create_check_constraint("ck_users_role", "users", "role IN ('user', 'admin')")
    op.create_check_constraint("ck_users_tier", "users", "tier IN ('free', 'paid')")


def downgrade() -> None:
    op.drop_constraint("ck_users_tier", "users", type_="check")
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.drop_column("users", "tier")
    op.drop_column("users", "role")
