"""Store the recorded time of an effort

Adds ``training_activity_efforts.recorded_seconds``: the time the samples of an activity hold whatever their channels,
each pause capped at its threshold. A check constraint holds that it is NULL without a histogram; a histogram without it
is an effort computed before this revision.

It starts NULL for every existing effort, whose version is below the one that computes it: the data migration of row 25
computes them again where it has yet to run, the hourly effort sweep elsewhere.

The downgrade drops the constraint and the column, and sets the efforts of a later version back to version 3, the last
one without this value: an upgrade run again then finds them not current, so they are computed again.

Revision ID: a2d7c4e9b516
Revises: f3c8a5d2e947
Create Date: 2026-12-19 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a2d7c4e9b516"
down_revision: str | None = "f3c8a5d2e947"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the recorded time, and the constraint that holds it with the histogram."""
    op.add_column(
        "training_activity_efforts",
        sa.Column(
            "recorded_seconds",
            sa.Double(),
            nullable=True,
            comment="Seconds held by the samples, whatever their channels, pauses capped; NULL without hr_seconds",
        ),
    )
    op.create_check_constraint(
        "ck_training_activity_efforts_recorded_with_histogram",
        "training_activity_efforts",
        "recorded_seconds IS NULL OR hr_seconds IS NOT NULL",
    )


def downgrade() -> None:
    """Drop the constraint and the recorded time, and set the efforts that had it back to version 3."""
    op.drop_constraint(
        "ck_training_activity_efforts_recorded_with_histogram", "training_activity_efforts", type_="check"
    )
    op.drop_column("training_activity_efforts", "recorded_seconds")
    op.execute(sa.text("UPDATE training_activity_efforts SET effort_version = 3 WHERE effort_version > 3"))
