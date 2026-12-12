"""Add the track overview of an activity's samples

The global map draws every track of a user at once, which the full-resolution samples are too large for.
``activity_samples.track_overview`` holds a simplified copy of the positions as an encoded polyline, empty when there is
no line to draw. The column starts NULL: samples stored from now on fill it when they are stored, the v0.22 reprocess
included, and a data migration (id 18) fills it for the rows stored before, so the upgrade does not wait on every
stored track. The migration is registered pending when there are samples, as a v0.22 beta stored, and executed on a
database without any, such as a new install or one upgrading from v0.21, whose samples the reprocess stores later.

The downgrade deletes the migration row and drops the column.

Revision ID: 3f6b2d8a9c41
Revises: 4dd2f2f9eaa0
Create Date: 2026-12-11 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "3f6b2d8a9c41"
down_revision: str | None = "4dd2f2f9eaa0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The ``migrations`` row of the data migration that fills the column for the samples stored before it.
_TRACK_OVERVIEWS_MIGRATION_ID = 18


def upgrade() -> None:
    """Add the nullable column and register the data migration that fills it."""
    op.add_column(
        "activity_samples",
        sa.Column(
            "track_overview",
            sa.Text(),
            nullable=True,
            comment="Simplified track as an encoded polyline, empty when there is no line to draw; NULL until computed",
        ),
    )
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v0.22.0', 'Compute the track overview of the samples stored before it', "
            "NOT EXISTS (SELECT 1 FROM activity_samples)"
        ).bindparams(id=_TRACK_OVERVIEWS_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the data migration row and drop the column."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_TRACK_OVERVIEWS_MIGRATION_ID))
    op.drop_column("activity_samples", "track_overview")
