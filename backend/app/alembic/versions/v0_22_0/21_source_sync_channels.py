"""Give a provider's source with no recorded channel its provider's sync channel

Revision ``9e3b7a2c5d18`` left a Garmin source's channel empty unless the activity's import record said it was bulk
imported, and a source converted from a provider id column without one at all, as the arrival was not recorded. A
Garmin or Strava source is now taken to have come through that provider's sync, as the application stores one whose
channel it is not given: ``garmin_sync`` for a Garmin source and ``strava_sync`` for a Strava one. A channel already
recorded, ``bulk_import`` included, is kept.

The downgrade keeps the channels: an earlier v0.22 revision stores them too, and which ones this revision filled is not
recorded.

Revision ID: e6b3f9a1c4d7
Revises: a47c3e9b1f62
Create Date: 2026-12-05 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e6b3f9a1c4d7"
down_revision: str | None = "a47c3e9b1f62"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Fill the channel of each Garmin and Strava source that has none."""
    op.execute(
        sa.text(
            "UPDATE activity_sources "
            "SET channel = CASE kind WHEN 'garmin' THEN 'garmin_sync' ELSE 'strava_sync' END "
            "WHERE channel IS NULL AND kind IN ('garmin', 'strava')"
        )
    )


def downgrade() -> None:
    """Keep the channels; which ones the upgrade filled is not recorded."""
