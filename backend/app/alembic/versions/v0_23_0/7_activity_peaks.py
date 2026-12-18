"""Add ``activity_peaks`` and queue the backfill of the peaks of stored samples

``activity_peaks`` holds, for each ``activity_samples`` row, the best efforts of its activity: the best mean heart rate
over 5 s, 20 min and 60 min, the best mean power over 20 min, the best normalized power over 60 min and the best mean
speed over 45 min, each NULL when the samples hold no such channel or no stretch of recording as long as its window. A
row with every column NULL marks samples that were looked at and hold no peak. The foreign key to ``activity_samples``
deletes the peaks with their samples.

Peaks are written with their samples from now on, including by a reprocess. The upgrade registers the data migration
that computes the peaks of the samples already stored (id 22): pending when a samples row exists, executed otherwise,
such as on a new install or an upgrade from v0.21, whose samples the reprocess stores later with their peaks. The
downgrade drops the table and deletes the row; the peaks are derived data and are computed again.

Revision ID: f7ee54cd9e8e
Revises: b7d41e9a3c62
Create Date: 2026-12-17 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f7ee54cd9e8e"
down_revision: str | None = "b7d41e9a3c62"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "activity_peaks"

#: The ``migrations`` row of the peaks backfill.
_BACKFILL_MIGRATION_ID = 22

#: The peak columns with their comment.
_PEAK_COLUMNS: tuple[tuple[str, str], ...] = (
    ("heart_rate_5s", "Best mean heart rate over 5 seconds, in bpm; NULL when there is none"),
    ("heart_rate_20m", "Best mean heart rate over 20 minutes, in bpm; NULL when there is none"),
    ("heart_rate_60m", "Best mean heart rate over 60 minutes, in bpm; NULL when there is none"),
    ("power_20m", "Best mean power over 20 minutes, in watts; NULL when there is none"),
    ("normalized_power_60m", "Best normalized power over 60 minutes, in watts; NULL when there is none"),
    ("speed_45m", "Best mean speed over 45 minutes, in m/s; NULL when there is none"),
)


def upgrade() -> None:
    """Create ``activity_peaks`` and register the backfill data migration."""
    op.create_table(
        _TABLE,
        sa.Column(
            "activity_id",
            sa.Uuid(),
            sa.ForeignKey("activity_samples.activity_id", ondelete="CASCADE"),
            primary_key=True,
            comment="Activity whose samples the peaks are derived from",
        ),
        *(sa.Column(name, sa.REAL(), nullable=True, comment=comment) for name, comment in _PEAK_COLUMNS),
    )
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v0.23.0', 'Store the peak efforts of the activity samples stored before v0.23.0', "
            "NOT EXISTS (SELECT 1 FROM activity_samples)"
        ).bindparams(id=_BACKFILL_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the backfill data migration row and drop ``activity_peaks``."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_BACKFILL_MIGRATION_ID))
    op.drop_table(_TABLE)
