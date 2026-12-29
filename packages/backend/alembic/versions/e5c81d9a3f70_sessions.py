"""add sessions, verified emails, and accounts without a storage token

Revision ID: e5c81d9a3f70
Revises: d27f4b8c61ea
Create Date: 2026-12-29

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e5c81d9a3f70"
down_revision: Union[str, Sequence[str], None] = "d27f4b8c61ea"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _time(name: str, **kwargs) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, **kwargs)


def upgrade() -> None:
    op.create_table(
        "sessions",
        sa.Column(
            "id",
            sa.UUID(),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column(
            "user_id",
            sa.UUID(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("device", sa.String(255), nullable=False),
        _time("created_at", server_default=sa.text("now()")),
        _time("last_seen_at", server_default=sa.text("now()")),
        _time("expires_at"),
    )
    # The new sign-in doesn't ask for access to GitHub repos or Google Drive.
    op.alter_column("user_oauth_accounts", "encrypted_access_token", nullable=True)
    # False for the accounts there are: whether theirs was verified isn't known.
    op.add_column(
        "user_oauth_accounts",
        sa.Column(
            "email_verified", sa.Boolean(), nullable=False, server_default="false"
        ),
    )


def downgrade() -> None:
    op.drop_column("user_oauth_accounts", "email_verified")
    op.execute(
        "UPDATE user_oauth_accounts SET encrypted_access_token = ''"
        " WHERE encrypted_access_token IS NULL"
    )
    op.alter_column("user_oauth_accounts", "encrypted_access_token", nullable=False)
    op.drop_table("sessions")
