"""Retire the v0.22 data migrations that only the upgrade from v0.21 needed

The handlers of data migrations 16 (merge the activities of one effort stored apart), 17 (make private the copies
that lost a shared Strava id) and 18 (build the heatmap tracks of samples stored without one) are removed, so their
rows leave the ``migrations`` table. The upgrade gate (revision ``89816b85d583``) has already refused an install on
which one of them was pending. Row 15, the activity reprocess, stays: its walk recomputes the activities stored below
the current analysis version.

``migration_lost_strava_copies``, the record revision ``9e3b7a2c5d18`` filled for row 17 and row 17 emptied, goes too.

The revision is irreversible.

Revision ID: b068c7658534
Revises: d4b8a1e7c935
Create Date: 2026-12-20 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b068c7658534"
down_revision: str | None = "d4b8a1e7c935"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Delete the retired data migration rows and drop the lost Strava copies record."""
    op.execute(sa.text("DELETE FROM migrations WHERE id IN (16, 17, 18)"))
    op.drop_table("migration_lost_strava_copies")


def downgrade() -> None:
    """Refuse to downgrade.

    Raises:
        NotImplementedError: Always; the deleted rows and the dropped table cannot be rebuilt.
    """
    raise NotImplementedError(
        "Retiring the data migrations cannot be reversed: restore the database from the backup taken before "
        "the upgrade."
    )
