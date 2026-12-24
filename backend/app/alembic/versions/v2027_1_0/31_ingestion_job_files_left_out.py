"""Record how many files a bulk import left out because they hold no activity

A Garmin data export, or a folder copied off a watch, holds FIT files of daily monitoring, sleep and more besides the
activities. ``files_left_out`` counts them on the job, and ``files_total`` no longer includes them. It is nullable: it
is empty for a job that is not a bulk import, until the import has looked at its files, and for an import that ran
before this revision.

The downgrade drops the column.

Revision ID: 7e2f4b8d6a13
Revises: 3c7a5e9d1b48
Create Date: 2026-12-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7e2f4b8d6a13"
down_revision: str | None = "3c7a5e9d1b48"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the count of files a bulk import left out."""
    op.add_column(
        "activity_ingestion_jobs",
        sa.Column(
            "files_left_out",
            sa.Integer(),
            nullable=True,
            comment="Files of a bulk import's archive that hold no activity; NULL until its first batch has looked",
        ),
    )


def downgrade() -> None:
    """Drop the count."""
    op.drop_column("activity_ingestion_jobs", "files_left_out")
