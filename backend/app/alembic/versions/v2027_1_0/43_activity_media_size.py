"""Add the size of a stored activity media file

``activity_media.size_bytes`` holds the bytes of the file as stored, which add up to the storage an account's activity
media uses. The column starts NULL: media stored from now on records its size when it is stored, and a data migration
(id 28) reads it for the media stored before, so the upgrade does not wait on the storage. The migration is registered
pending when there is media, and executed on a database without any, such as a new install.

The downgrade deletes the migration row and drops the column.

Revision ID: 5d1f8a3c6e90
Revises: c7e1b95d2f48
Create Date: 2026-12-24 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5d1f8a3c6e90"
down_revision: str | None = "c7e1b95d2f48"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The ``migrations`` row of the data migration that reads the size of the media stored before the column.
_MEDIA_SIZES_MIGRATION_ID = 28


def upgrade() -> None:
    """Add the nullable column and register the data migration that fills it."""
    op.add_column(
        "activity_media",
        sa.Column(
            "size_bytes",
            sa.BigInteger(),
            nullable=True,
            comment="Bytes of the media file as stored; NULL when not known, such as for a missing file",
        ),
    )
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v2027.1.0', 'Read the size of the activity media stored before it', "
            "NOT EXISTS (SELECT 1 FROM activity_media)"
        ).bindparams(id=_MEDIA_SIZES_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the data migration row and drop the column."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_MEDIA_SIZES_MIGRATION_ID))
    op.drop_column("activity_media", "size_bytes")
