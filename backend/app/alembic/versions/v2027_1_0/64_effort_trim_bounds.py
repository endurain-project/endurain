"""Record the trim window an effort was computed from

Adds nullable first and last requested sample offsets to ``training_activity_efforts``. An effort computed before an
activity is trimmed or its trim window is changed is stale even when its samples and algorithm version are unchanged.

The downgrade drops both columns.

Revision ID: 8f2a6c1d94b7
Revises: 3c1f8b47ae09
Create Date: 2026-12-27 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8f2a6c1d94b7"
down_revision: str | None = "3c1f8b47ae09"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the nullable computation trim bounds to stored efforts."""
    op.add_column(
        "training_activity_efforts",
        sa.Column(
            "trim_start_ms",
            sa.Integer(),
            nullable=True,
            comment="First requested sample offset the effort read; ms from recording start, NULL when untrimmed",
        ),
    )
    op.add_column(
        "training_activity_efforts",
        sa.Column(
            "trim_end_ms",
            sa.Integer(),
            nullable=True,
            comment="Last requested sample offset the effort read; ms from recording start, NULL when untrimmed",
        ),
    )
    op.create_check_constraint(
        "ck_training_activity_efforts_trim_bounds_together",
        "training_activity_efforts",
        "(trim_start_ms IS NULL) = (trim_end_ms IS NULL)",
    )
    op.create_check_constraint(
        "ck_training_activity_efforts_trim_bounds_ordered",
        "training_activity_efforts",
        "trim_end_ms IS NULL OR trim_end_ms >= trim_start_ms",
    )


def downgrade() -> None:
    """Drop the computation trim bounds."""
    op.drop_constraint(
        "ck_training_activity_efforts_trim_bounds_ordered",
        "training_activity_efforts",
        type_="check",
    )
    op.drop_constraint(
        "ck_training_activity_efforts_trim_bounds_together",
        "training_activity_efforts",
        type_="check",
    )
    op.drop_column("training_activity_efforts", "trim_end_ms")
    op.drop_column("training_activity_efforts", "trim_start_ms")
