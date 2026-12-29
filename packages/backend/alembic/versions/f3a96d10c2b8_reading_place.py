"""add how far someone has read, and indexes for the library

Revision ID: f3a96d10c2b8
Revises: e5c81d9a3f70
Create Date: 2026-12-29

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f3a96d10c2b8"
down_revision: Union[str, Sequence[str], None] = "e5c81d9a3f70"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEXES = {
    "ix_annotation_sets_pdf_id": ("annotation_sets", "pdf_id"),
    "ix_annotations_set_id": ("annotations", "set_id"),
    "ix_pdf_collections_collection_id": ("pdf_collections", "collection_id"),
}


def upgrade() -> None:
    op.add_column("pdfs", sa.Column("last_page", sa.Integer()))
    op.add_column("pdfs", sa.Column("last_read_at", sa.DateTime(timezone=True)))
    for name, (table, column) in _INDEXES.items():
        op.create_index(name, table, [column])


def downgrade() -> None:
    for name, (table, _) in _INDEXES.items():
        op.drop_index(name, table_name=table)
    op.drop_column("pdfs", "last_read_at")
    op.drop_column("pdfs", "last_page")
