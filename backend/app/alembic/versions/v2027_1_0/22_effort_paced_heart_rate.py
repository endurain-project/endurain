"""Store the grade-adjusted meters and the moving seconds at each heart rate of an effort

Adds ``training_activity_efforts.hr_graded_meters`` and ``hr_moving_seconds``, aligned with ``hr_seconds``: the meters,
adjusted for the grade, covered on foot at each heart rate, and the seconds they were covered in. Check constraints hold
that they are NULL together, and NULL without a histogram.

Both start NULL for every existing effort: the data migration of row 25 computes the efforts, these values included.

The downgrade drops the constraints and the columns, and sets the efforts of a later version back to version 2, the last
one without these values: an upgrade run again then finds them not current, so they are computed again.

Revision ID: f3c8a5d2e947
Revises: e6b3d9f1a572
Create Date: 2026-12-19 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f3c8a5d2e947"
down_revision: str | None = "e6b3d9f1a572"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the meters and the moving seconds at each heart rate, and the constraints that hold them together."""
    op.add_column(
        "training_activity_efforts",
        sa.Column(
            "hr_graded_meters",
            postgresql.ARRAY(sa.REAL()),
            nullable=True,
            comment="Grade-adjusted meters at each bpm of hr_seconds; NULL off foot or without moving heart-rate time",
        ),
    )
    op.add_column(
        "training_activity_efforts",
        sa.Column(
            "hr_moving_seconds",
            postgresql.ARRAY(sa.REAL()),
            nullable=True,
            comment="Seconds of hr_graded_meters; samples below the moving speed or without one left out; NULL with it",
        ),
    )
    op.create_check_constraint(
        "ck_training_activity_efforts_hr_paced_together",
        "training_activity_efforts",
        "(hr_graded_meters IS NULL) = (hr_moving_seconds IS NULL)",
    )
    op.create_check_constraint(
        "ck_training_activity_efforts_hr_paced_with_histogram",
        "training_activity_efforts",
        "hr_graded_meters IS NULL OR hr_seconds IS NOT NULL",
    )


def downgrade() -> None:
    """Drop the constraints, the meters and the moving seconds, and set the efforts that had them back to version 2."""
    op.drop_constraint(
        "ck_training_activity_efforts_hr_paced_with_histogram", "training_activity_efforts", type_="check"
    )
    op.drop_constraint("ck_training_activity_efforts_hr_paced_together", "training_activity_efforts", type_="check")
    op.drop_column("training_activity_efforts", "hr_moving_seconds")
    op.drop_column("training_activity_efforts", "hr_graded_meters")
    op.execute(sa.text("UPDATE training_activity_efforts SET effort_version = 2 WHERE effort_version > 2"))
