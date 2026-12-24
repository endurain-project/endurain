"""Store a night's breaths per minute with a decimal

``avg_respiration``, ``lowest_respiration`` and ``highest_respiration`` of ``health_sleep`` become ``NUMERIC(4, 1)``.
Garmin Connect reports them with a decimal, which the integer columns cut off. The stored values keep their number;
one outside 0 to 100, which the API no longer accepts and the new type might not hold, is cleared.

The downgrade cuts the decimals off.

Revision ID: c4e7a1d95f38
Revises: 7a3e9c5d2b86
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4e7a1d95f38"
down_revision: str | None = "7a3e9c5d2b86"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Each column with its comment.
_COLUMNS = (
    ("avg_respiration", "Average respiration rate"),
    ("lowest_respiration", "Lowest respiration rate"),
    ("highest_respiration", "Highest respiration rate"),
)


def upgrade() -> None:
    """Give the respiration rates a decimal."""
    for column, comment in _COLUMNS:
        op.alter_column(
            "health_sleep",
            column,
            existing_type=sa.Integer(),
            type_=sa.Numeric(precision=4, scale=1),
            existing_nullable=True,
            existing_comment=comment,
            postgresql_using=f"CASE WHEN {column} BETWEEN 0 AND 100 THEN {column} END",
        )


def downgrade() -> None:
    """Cut the decimals off the respiration rates."""
    for column, comment in _COLUMNS:
        op.alter_column(
            "health_sleep",
            column,
            existing_type=sa.Numeric(precision=4, scale=1),
            type_=sa.Integer(),
            existing_nullable=True,
            existing_comment=comment,
            postgresql_using=f"trunc({column})::integer",
        )
