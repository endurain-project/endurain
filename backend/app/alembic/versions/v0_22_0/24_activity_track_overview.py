"""Add the track overview of an activity's samples

The global map draws every track of a user at once, which the full-resolution samples are too large for.
``activity_samples.track_overview`` holds a simplified copy of the positions as an encoded polyline, empty when there is
no line to draw. The column starts NULL: samples stored from now on fill it when they are stored, the v0.22 reprocess
included, and the activity-streams backfill fills it for the rows stored before, so the upgrade does not wait on every
stored track.

The downgrade drops the column.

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


def upgrade() -> None:
    """Add the nullable column."""
    op.add_column(
        "activity_samples",
        sa.Column(
            "track_overview",
            sa.Text(),
            nullable=True,
            comment="Simplified track as an encoded polyline, empty when there is no line to draw; NULL until computed",
        ),
    )


def downgrade() -> None:
    """Drop the column."""
    op.drop_column("activity_samples", "track_overview")
