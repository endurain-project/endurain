"""Queue the compression of the activity files stored before v2027.1.0

Adds ``activity_file_replaced_blobs``, the keys of the old blobs a compressed copy replaced and the walk has not deleted
yet. From v2027.1.0 a retained activity file is stored gzip-compressed, under a key ending in ``.gz``; the upgrade
registers the data migration that compresses the files stored before (id 24): pending when an activity exists,
executed otherwise, such as on a new install. With an activity the walk runs even when no file is retained: blobs stored
before v0.22 that no row names may be left under ``processed/``, and the walk deletes them when it ends.

The downgrade deletes the row and drops the table. It does not decompress the files already compressed: the code of
the previous release cannot read a ``.gz`` blob, so a database downgraded after files were compressed has to be
restored from a backup taken before the upgrade, or the files are lost to that release.

Revision ID: 4b9e2c7a1d35
Revises: a3e7c1d94b28
Create Date: 2026-12-18 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4b9e2c7a1d35"
down_revision: str | None = "a3e7c1d94b28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The ``migrations`` row of the file compression.
_COMPRESSION_MIGRATION_ID = 24


def upgrade() -> None:
    """Create the replaced blobs table and register the file compression data migration."""
    op.create_table(
        "activity_file_replaced_blobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "storage_key",
            sa.String(length=255),
            nullable=False,
            comment=(
                "Key of an old blob in the activity-files storage area that a compressed copy replaced, "
                "deleted once no reader holds it"
            ),
        ),
        sa.Column(
            "replaced_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment="When the compressed copy replaced the blob",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_key"),
    )
    op.create_index("ix_activity_file_replaced_blobs_replaced_at", "activity_file_replaced_blobs", ["replaced_at"])
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v2027.1.0', 'Compress the activity files stored before v2027.1.0', "
            "NOT EXISTS (SELECT 1 FROM activities)"
        ).bindparams(id=_COMPRESSION_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the file compression data migration row and drop the replaced blobs table; the compressed files stay."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_COMPRESSION_MIGRATION_ID))
    op.drop_index("ix_activity_file_replaced_blobs_replaced_at", table_name="activity_file_replaced_blobs")
    op.drop_table("activity_file_replaced_blobs")
