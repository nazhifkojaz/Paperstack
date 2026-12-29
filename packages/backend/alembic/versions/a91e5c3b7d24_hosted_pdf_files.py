"""add where a PDF is in our own storage

Revision ID: a91e5c3b7d24
Revises: c4d8a1f07e35
Create Date: 2026-12-29

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a91e5c3b7d24"
down_revision: Union[str, Sequence[str], None] = "c4d8a1f07e35"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("pdfs", sa.Column("storage_key", sa.String(255), nullable=True))
    op.add_column("pdfs", sa.Column("sha256", sa.String(64), nullable=True))
    op.add_column(
        "pdfs", sa.Column("stored_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("pdfs", "stored_at")
    op.drop_column("pdfs", "sha256")
    op.drop_column("pdfs", "storage_key")
