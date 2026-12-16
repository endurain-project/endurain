"""Record the retained file an activity referenced on its deletion tombstone

``activity_deletions.file_id`` names the retained source file row the deleted activity referenced, so the daily
reconciliation of the retained files reads the recent tombstones instead of every file. It has no foreign key: the
tombstone outlives the file row. A partial index on ``activity_deletions (deleted_at, id)`` for the tombstones that name
a file serves that read. Tombstones written before this revision carry no file; the deletion event already cleaned up
their files.

The downgrade drops the index and the column.

Revision ID: 7e2b4d9a1c56
Revises: 4c9e1a7d3b68
Create Date: 2026-11-28 00:00:01.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7e2b4d9a1c56"
down_revision: str | None = "4c9e1a7d3b68"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the file column and the index of the tombstones that name a file."""
    op.add_column(
        "activity_deletions",
        sa.Column(
            "file_id",
            sa.Uuid(),
            nullable=True,
            comment="Retained source file row the deleted activity referenced; no foreign key",
        ),
    )
    op.create_index(
        "ix_activity_deletions_with_file_deleted_at_id",
        "activity_deletions",
        ["deleted_at", "id"],
        postgresql_where=sa.text("file_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Drop the index and the file column."""
    op.drop_index("ix_activity_deletions_with_file_deleted_at_id", table_name="activity_deletions")
    op.drop_column("activity_deletions", "file_id")
