"""Store which source an activity's data comes from

``activity_sources`` gains ``is_primary``, true for the one source that supplied the activity's data. For the
activities that exist it is the best source, and of equals the oldest. Of two that arrived together it is the file: a
Garmin data export stores its file and the Garmin activity the file is of in one transaction. Strava counts there as no
better than a manual entry, because a Strava activity is attached to an activity that exists and never replaces its
data. Every activity gets its ``updated_at`` stamped, so ``/sync`` sends it again with its primary source. No
``version`` moves: a client does not edit the sources.

The downgrade drops the column.

Revision ID: b3d8f60a271e
Revises: 7a1c4e9d52b8
Create Date: 2026-12-29 10:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b3d8f60a271e"
down_revision: str | None = "7a1c4e9d52b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "activity_sources"
_INDEX = "uq_activity_sources_primary"


def upgrade() -> None:
    """Add the column, mark one source per activity and keep it to one."""
    op.add_column(
        _TABLE,
        sa.Column(
            "is_primary",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Whether the activity's data comes from this source",
        ),
    )
    op.execute(
        "UPDATE activity_sources SET is_primary = true WHERE id IN ("
        "SELECT DISTINCT ON (activity_id) id FROM activity_sources "
        "ORDER BY activity_id, CASE WHEN kind = 'strava' THEN -1 ELSE precedence END DESC, received_at, "
        "kind <> 'file', id)"
    )
    op.execute("UPDATE activities SET updated_at = now()")
    op.create_index(_INDEX, _TABLE, ["activity_id"], unique=True, postgresql_where=sa.text("is_primary"))


def downgrade() -> None:
    """Drop the column with its index."""
    op.drop_index(_INDEX, table_name=_TABLE, postgresql_where=sa.text("is_primary"))
    op.drop_column(_TABLE, "is_primary")
