"""Store the normalized grade-adjusted speed of an effort and the moving time it covers

Replaces ``training_activity_efforts.graded_speed``, the time-weighted mean of the grade-adjusted moving speed, with
``normalized_graded_speed``, that speed normalized as power is (a rolling 30-second mean, then the 4th root of the mean
of its 4th powers), and ``moving_seconds``, the moving time it covers, which the pace load lasts. A check constraint
holds that both are NULL or neither.

Both start NULL for every existing effort, whose version is below the one that computes them: the data migration of
row 25 computes them again where it has yet to run, the hourly effort sweep elsewhere. Until then, the pace load of such
an activity is measured from its distance over its active time.

The downgrade drops the constraint and both columns, adds ``graded_speed`` back empty, and sets the efforts of a later
version back to version 3, below the version the downgraded code computes: it then finds them not current, so it
computes them again, its mean speed included.

Revision ID: c6f1b8e3a924
Revises: a2d7c4e9b516
Create Date: 2026-12-21 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c6f1b8e3a924"
down_revision: str | None = "a2d7c4e9b516"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Replace the mean speed with the normalized speed and its moving time, held together by a constraint."""
    op.drop_column("training_activity_efforts", "graded_speed")
    op.add_column(
        "training_activity_efforts",
        sa.Column(
            "normalized_graded_speed",
            sa.Double(),
            nullable=True,
            comment="Normalized grade-adjusted moving speed in m/s; NULL with less moving time than its rolling window",
        ),
    )
    op.add_column(
        "training_activity_efforts",
        sa.Column(
            "moving_seconds",
            sa.Double(),
            nullable=True,
            comment="Moving seconds the normalized grade-adjusted speed covers, pauses capped; NULL with it",
        ),
    )
    op.create_check_constraint(
        "ck_training_activity_efforts_speed_with_moving_seconds",
        "training_activity_efforts",
        "(normalized_graded_speed IS NULL) = (moving_seconds IS NULL)",
    )


def downgrade() -> None:
    """Restore the mean speed column, empty, and set the efforts of a later version back to version 3."""
    op.drop_constraint(
        "ck_training_activity_efforts_speed_with_moving_seconds", "training_activity_efforts", type_="check"
    )
    op.drop_column("training_activity_efforts", "moving_seconds")
    op.drop_column("training_activity_efforts", "normalized_graded_speed")
    op.add_column(
        "training_activity_efforts",
        sa.Column(
            "graded_speed",
            sa.Double(),
            nullable=True,
            comment="Grade-adjusted moving speed in m/s; NULL when the activity has no moving speed samples",
        ),
    )
    op.execute(sa.text("UPDATE training_activity_efforts SET effort_version = 3 WHERE effort_version > 3"))
