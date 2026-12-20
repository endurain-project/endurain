"""Drop the activity storage of releases before v0.22

``activities_streams`` held an activity's time series as one row of waypoints per type. The v0.22 reprocess data
migration (row 15) rewrote every activity's series as an ``activity_samples`` row, and the upgrade gate (revision
``89816b85d583``) has refused an install on which it had not finished, so nothing reads the table.

``activities.dedup_key`` and its unique index made a re-import a no-op before ``activity_sources`` did; nothing writes
or reads it. ``activities.strava_activity_id`` and ``activities.garminconnect_activity_id``, with the index on the
first, held the provider ids that ``activity_sources`` holds now; nothing reads them.

The downgrade adds the table, the columns and the indexes back, empty: v0.22 reads no value from any of them.

Revision ID: 94c6d99533e0
Revises: b068c7658534
Create Date: 2026-12-20 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "94c6d99533e0"
down_revision: str | None = "b068c7658534"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop the stream table, the legacy idempotency key and the legacy provider id columns."""
    op.drop_table("activities_streams")
    op.drop_index("uq_activities_user_dedup_key", table_name="activities")
    op.drop_index("ix_activities_user_id_strava_activity_id", table_name="activities")
    op.drop_column("activities", "dedup_key")
    op.drop_column("activities", "strava_activity_id")
    op.drop_column("activities", "garminconnect_activity_id")


def downgrade() -> None:
    """Add the table, the columns and the indexes back, empty."""
    op.add_column(
        "activities",
        sa.Column("garminconnect_activity_id", sa.BigInteger(), nullable=True, comment="Garmin Connect activity ID"),
    )
    op.add_column(
        "activities", sa.Column("strava_activity_id", sa.BigInteger(), nullable=True, comment="Strava activity ID")
    )
    op.add_column(
        "activities",
        sa.Column(
            "dedup_key",
            sa.String(length=255),
            nullable=True,
            comment="Stable idempotency key (provider id or content hash) to no-op re-imports",
        ),
    )
    op.create_index("ix_activities_user_id_strava_activity_id", "activities", ["user_id", "strava_activity_id"])
    op.create_index("uq_activities_user_dedup_key", "activities", ["user_id", "dedup_key"], unique=True)
    op.create_table(
        "activities_streams",
        sa.Column(
            "stream_type",
            sa.Integer(),
            nullable=False,
            comment="Stream type (1-HR, 2-Power, 3-Cadence, 4-Elevation, 5-Velocity, 6-Pace, 7-lat/lon)",
        ),
        sa.Column("stream_waypoints", sa.JSON(), nullable=False, comment="Store waypoints data"),
        sa.Column("strava_activity_stream_id", sa.Integer(), nullable=True, comment="Strava activity stream ID"),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("activity_id", sa.Uuid(), nullable=False, comment="Activity ID that the activity stream belongs"),
        sa.ForeignKeyConstraint(["activity_id"], ["activities.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_activities_streams_activity_id", "activities_streams", ["activity_id"])
