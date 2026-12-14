"""Add the distance channel to ``activity_samples``

``activity_samples.distance`` holds each sample's distance from the activity start in meters, the running total of
the distance the analysis gives each sample, so it ends at the activity's distance. It is NULL when the activity covers
none. Like every other channel it is as long as ``offsets_ms`` when set, checked by
``ck_activity_samples_distance_len``, and stored with ``lz4`` compression.

The column starts NULL on every row. The analysis version that comes with it has the reprocess fill it in for every
activity whose file is retained; one without a file keeps it NULL.

The downgrade drops the column and its constraint.

Revision ID: f2a6c9d41b37
Revises: 8e4a1d6c2f95
Create Date: 2026-12-14 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f2a6c9d41b37"
down_revision: str | None = "8e4a1d6c2f95"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "activity_samples"
_COLUMN = "distance"
_CONSTRAINT = f"ck_{_TABLE}_{_COLUMN}_len"


def upgrade() -> None:
    """Add ``activity_samples.distance``, NULL for every row, with its length check and ``lz4`` compression."""
    op.add_column(
        _TABLE,
        sa.Column(
            _COLUMN,
            postgresql.ARRAY(sa.REAL()),
            nullable=True,
            comment="Distance from the activity start per sample, in meters; NULL when the activity covers none",
        ),
    )
    op.create_check_constraint(
        _CONSTRAINT, _TABLE, f"{_COLUMN} IS NULL OR cardinality({_COLUMN}) = cardinality(offsets_ms)"
    )
    op.execute(sa.text(f"ALTER TABLE {_TABLE} ALTER COLUMN {_COLUMN} SET COMPRESSION lz4"))


def downgrade() -> None:
    """Drop the column and its length check."""
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.drop_column(_TABLE, _COLUMN)
