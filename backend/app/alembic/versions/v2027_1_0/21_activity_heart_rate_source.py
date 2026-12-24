"""Record the heart-rate sensors each activity's file names

Adds ``activities.heart_rate_source``: whether the file names an external heart-rate sensor (1), the recording device's
own sensor alone (2) or each for part of the file (3). It is NULL for an activity without a heart rate and for one whose
source does not say.

The column starts NULL for every stored activity. The data migration registered here as row 26 reads the sources from
the retained files with the API open. It is registered executed when no activity references a retained file row: a
database upgraded from v0.21 has none yet, and its reprocess (row 15) writes the column with the other values it reads.

The downgrade deletes that row and drops the column.

Revision ID: e6b3d9f1a572
Revises: d7a2f9c4b813
Create Date: 2026-12-18 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e6b3d9f1a572"
down_revision: str | None = "d7a2f9c4b813"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The ``migrations`` row of the data migration that reads the sources of the stored activities from their files.
_HEART_RATE_SOURCES_MIGRATION_ID = 26


def upgrade() -> None:
    """Add ``heart_rate_source``, NULL for every existing activity, and register the data migration that fills it."""
    op.add_column(
        "activities",
        sa.Column(
            "heart_rate_source",
            sa.SmallInteger(),
            nullable=True,
            comment="Heart-rate sensors the file names: 1 - external, 2 - wrist, 3 - mixed; NULL when unknown",
        ),
    )
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v2027.1.0', 'Read the heart-rate source of the activities stored before it from their files', "
            "NOT EXISTS (SELECT 1 FROM activities WHERE file_id IS NOT NULL)"
        ).bindparams(id=_HEART_RATE_SOURCES_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the data migration row, then drop ``heart_rate_source``."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_HEART_RATE_SOURCES_MIGRATION_ID))
    op.drop_column("activities", "heart_rate_source")
