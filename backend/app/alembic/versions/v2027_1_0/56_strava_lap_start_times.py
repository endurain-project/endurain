"""Move the laps of Strava activities from local time to the UTC time they started at

The laps of an activity whose data came from Strava were stored at their local time as if it were UTC. The first lap
starts with the activity, whose own ``start_time`` is UTC, so the gap between the two is the offset of the time zone.
Every lap of the activity moves by it, rounded to a quarter of an hour as every offset is, and the activity's
``updated_at`` is stamped. Laps that start with their activity have no gap, so a second run changes nothing.

An activity whose gap is no time zone's offset is left alone and logged.

The downgrade changes nothing: the laps are right for the earlier code too.

Revision ID: 4e7a2c9f1d63
Revises: b3d8f60a271e
Create Date: 2026-12-29 16:30:00.000000

"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4e7a2c9f1d63"
down_revision: str | None = "b3d8f60a271e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.strava_lap_start_times")

#: Seconds in a quarter of an hour, which every time zone's offset is a multiple of.
_QUARTER = 900
#: The largest offset of a time zone, in seconds.
_MAX_OFFSET = 14 * 3600
#: Seconds the first lap may start away from its activity.
_TOLERANCE = 60


def upgrade() -> None:
    """Move the laps, then log the activities whose laps start away from them by no time zone's offset."""
    # The seconds from the start of each Strava activity to its first lap, and the offset they are when one fits.
    op.execute(
        "CREATE TEMPORARY TABLE strava_lap_gaps AS "
        "SELECT activities.id AS activity_id, "
        "extract(epoch FROM min(activity_laps.start_time) - activities.start_time) AS seconds, "
        "CAST(NULL AS numeric) AS shift "
        "FROM activities "
        "JOIN activity_sources ON activity_sources.activity_id = activities.id "
        "AND activity_sources.is_primary AND activity_sources.kind = 'strava' "
        "JOIN activity_laps ON activity_laps.activity_id = activities.id "
        "GROUP BY activities.id"
    )
    op.execute(sa.text("DELETE FROM strava_lap_gaps WHERE abs(seconds) <= :tolerance").bindparams(tolerance=_TOLERANCE))
    op.execute(
        sa.text(
            "UPDATE strava_lap_gaps SET shift = round(seconds / :quarter) * :quarter "
            "WHERE abs(seconds - round(seconds / :quarter) * :quarter) <= :tolerance "
            "AND abs(round(seconds / :quarter) * :quarter) <= :max_offset"
        ).bindparams(quarter=_QUARTER, tolerance=_TOLERANCE, max_offset=_MAX_OFFSET)
    )
    op.execute(
        "UPDATE activity_laps SET start_time = start_time - make_interval(secs => gaps.shift) "
        "FROM strava_lap_gaps AS gaps WHERE activity_laps.activity_id = gaps.activity_id AND gaps.shift IS NOT NULL"
    )
    op.execute(
        "UPDATE activities SET updated_at = now() "
        "WHERE id IN (SELECT activity_id FROM strava_lap_gaps WHERE shift IS NOT NULL)"
    )
    left = (
        op.get_bind()
        .scalars(sa.text("SELECT activity_id FROM strava_lap_gaps WHERE shift IS NULL ORDER BY activity_id"))
        .all()
    )
    op.execute("DROP TABLE strava_lap_gaps")
    if left:
        logger.warning(
            "Left the lap start times of %d Strava activities as they are, because their distance from the start of "
            "the activity is no time zone's offset: %s",
            len(left),
            ", ".join(str(activity_id) for activity_id in left),
        )


def downgrade() -> None:
    """Change nothing: the laps are right for the earlier code too."""
