"""note when an account will be deleted

Revision ID: b7e2c4f1a935
Revises: f3a96d10c2b8
Create Date: 2026-12-30

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b7e2c4f1a935"
down_revision: Union[str, Sequence[str], None] = "f3a96d10c2b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("delete_after", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("users", "delete_after")
