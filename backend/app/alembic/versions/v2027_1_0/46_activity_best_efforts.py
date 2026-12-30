"""Add ``activity_best_efforts`` and queue the backfill of the best efforts of stored samples

``activity_best_efforts`` holds, for each ``activity_samples`` row, the fastest time over each distance and the highest
mean power over each window its samples are long enough for: one row each, so samples can have none. The foreign key to
``activity_samples`` deletes the efforts with their samples.

Best efforts are written with their samples from now on, including by a reprocess. The upgrade registers the data
migration that computes those of the samples already stored (id 30): pending when a samples row exists, executed
otherwise, such as on a new install. The downgrade drops the table and deletes the row; the efforts are derived data and
are computed again.

Revision ID: fe77da164f5d
Revises: 3e8b5f1c9d47
Create Date: 2026-12-26 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "fe77da164f5d"
down_revision: str | None = "3e8b5f1c9d47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "activity_best_efforts"

#: The ``migrations`` row of the best efforts backfill.
_BACKFILL_MIGRATION_ID = 30


def upgrade() -> None:
    """Create ``activity_best_efforts`` and register the backfill data migration."""
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "activity_id",
            sa.Uuid(),
            sa.ForeignKey("activity_samples.activity_id", ondelete="CASCADE"),
            nullable=False,
            comment="Activity whose samples the effort is derived from",
        ),
        sa.Column(
            "kind",
            sa.SmallInteger(),
            nullable=False,
            comment="What is measured: 1 to 14 a fastest time over a distance, 101 to 105 a highest mean power",
        ),
        sa.Column(
            "value",
            sa.Double(),
            nullable=False,
            comment="Elapsed seconds of a distance, or mean watts of a power window",
        ),
        sa.Column(
            "start_offset_ms",
            sa.Integer(),
            nullable=False,
            comment="Where the effort starts, in milliseconds from the activity start",
        ),
        sa.Column(
            "end_offset_ms",
            sa.Integer(),
            nullable=False,
            comment="Where the effort ends, in milliseconds from the activity start",
        ),
        sa.UniqueConstraint("activity_id", "kind", name="uq_activity_best_efforts_activity_id_kind"),
    )
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v2027.1.0', 'Store the best efforts of the activity samples stored before v2027.1.0', "
            "NOT EXISTS (SELECT 1 FROM activity_samples)"
        ).bindparams(id=_BACKFILL_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the backfill data migration row and drop ``activity_best_efforts``."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_BACKFILL_MIGRATION_ID))
    op.drop_table(_TABLE)
