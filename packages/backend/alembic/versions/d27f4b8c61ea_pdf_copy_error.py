"""add why a paper's file could not be copied to our own storage

Revision ID: d27f4b8c61ea
Revises: a91e5c3b7d24
Create Date: 2026-12-29

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d27f4b8c61ea"
down_revision: Union[str, Sequence[str], None] = "a91e5c3b7d24"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("pdfs", sa.Column("copy_error", sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column("pdfs", "copy_error")
