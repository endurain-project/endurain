"""Record the trim window of an activity

``activities.trim_start_ms`` and ``activities.trim_end_ms`` are the first and last sample offsets, in milliseconds
from the activity's start, that a trimmed activity keeps. Both are NULL for an activity that is not trimmed, so a trim
is a window the reads apply rather than a change to the stored samples: clearing both brings every sample back.

The two bounds are set and cleared together and cannot cross, which the checks enforce. Neither is indexed: a trim is
read with the activity it belongs to, never searched for.

The values an activity is listed with are recomputed from the kept samples when the window is set, so no existing row
changes and the downgrade only drops the columns.

Revision ID: 3c1f8b47ae09
Revises: c7a15e2b9d40
Create Date: 2026-12-19 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "3c1f8b47ae09"
down_revision: str | None = "c7a15e2b9d40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "activities"
_START = "trim_start_ms"
_END = "trim_end_ms"
_TOGETHER = "ck_activities_trim_bounds_together"
_ORDERED = "ck_activities_trim_bounds_ordered"


def upgrade() -> None:
    """Add the two bounds, NULL on every row, with the checks that make them one window."""
    op.add_column(
        _TABLE,
        sa.Column(
            _START,
            sa.Integer(),
            nullable=True,
            comment="First sample offset to keep, in ms from the start; NULL with trim_end_ms when untrimmed",
        ),
    )
    op.add_column(
        _TABLE,
        sa.Column(
            _END,
            sa.Integer(),
            nullable=True,
            comment="Last sample offset to keep, in ms from the start; NULL with trim_start_ms when untrimmed",
        ),
    )
    op.create_check_constraint(_TOGETHER, _TABLE, f"({_START} IS NULL) = ({_END} IS NULL)")
    op.create_check_constraint(_ORDERED, _TABLE, f"{_END} IS NULL OR {_END} >= {_START}")


def downgrade() -> None:
    """Drop the checks and the two bounds; the values an activity is listed with keep the trimmed ones."""
    op.drop_constraint(_ORDERED, _TABLE, type_="check")
    op.drop_constraint(_TOGETHER, _TABLE, type_="check")
    op.drop_column(_TABLE, _END)
    op.drop_column(_TABLE, _START)
