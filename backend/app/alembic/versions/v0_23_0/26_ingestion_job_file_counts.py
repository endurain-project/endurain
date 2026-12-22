"""Count the files a bulk import skipped and the rows it could not place, and name the files that failed

A bulk import reported every file it handled without error as done, so running an archive again said it had imported
every file. ``files_skipped`` now counts, of the done files, those that added nothing because everything in them was
already stored, ``rows_unmatched`` counts the manifest rows of multisport groups that could not be placed on a leg, and
``failed_files`` names the files that failed (base names, in the order they failed, capped by the
import). The three are nullable: a job that is not a bulk import, and a bulk import that ran before this revision, have
none of them.

The downgrade drops the three columns.

Revision ID: 5c8e1f3a7b94
Revises: d4a9e2c7f135
Create Date: 2026-12-21 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "5c8e1f3a7b94"
down_revision: str | None = "d4a9e2c7f135"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the skipped-file count, the unmatched-row count and the failed file names of a bulk import."""
    op.add_column(
        "activity_ingestion_jobs",
        sa.Column(
            "files_skipped",
            sa.Integer(),
            nullable=True,
            comment="Of the files done, those that added nothing because everything in them was already stored",
        ),
    )
    op.add_column(
        "activity_ingestion_jobs",
        sa.Column(
            "rows_unmatched",
            sa.Integer(),
            nullable=True,
            comment="Manifest rows of multisport groups that could not be placed on a leg",
        ),
    )
    op.add_column(
        "activity_ingestion_jobs",
        sa.Column(
            "failed_files",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
            comment="Base names of the files a bulk import could not import, in order, capped",
        ),
    )


def downgrade() -> None:
    """Drop the skipped-file count, the unmatched-row count and the failed file names."""
    op.drop_column("activity_ingestion_jobs", "failed_files")
    op.drop_column("activity_ingestion_jobs", "rows_unmatched")
    op.drop_column("activity_ingestion_jobs", "files_skipped")
