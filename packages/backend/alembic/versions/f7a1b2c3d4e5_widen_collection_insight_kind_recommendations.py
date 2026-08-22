"""widen collection_insight kind CHECK to allow 'recommendations'

Revision ID: f7a1b2c3d4e5
Revises: b3c4d5e6f7a8
Create Date: 2026-07-21 15:00:00.000000

"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "f7a1b2c3d4e5"
down_revision: Union[str, Sequence[str], None] = "b3c4d5e6f7a8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OLD_KINDS = "'synthesis', 'gaps', 'graph', 'comparison'"
_NEW_KINDS = "'synthesis', 'gaps', 'graph', 'comparison', 'recommendations'"
_CONSTRAINT = "ck_collection_insight_kind"
_TABLE = "collection_insights"


def upgrade() -> None:
    """Allow ``kind='recommendations'`` (cached related-work suggestions)."""
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, f"kind IN ({_NEW_KINDS})")


def downgrade() -> None:
    """Restore the pre-recommendations kind list.

    Any cached ``recommendations`` rows must be removed first or the
    re-added CHECK would reject them.
    """
    op.execute(f"DELETE FROM {_TABLE} WHERE kind = 'recommendations'")
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, f"kind IN ({_OLD_KINDS})")
