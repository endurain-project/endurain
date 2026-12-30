"""Correct the activity_ingestion_jobs cursor column comment

The ``activity_ingestion_jobs.cursor`` comment named only a bulk import's last archive member. A refresh over a long
window records, after each chunk, the ISO datetime the next chunk starts at, so the column is where either kind of
job resumes. Only the comment changes; no data does.

The downgrade restores the previous comment.

Revision ID: eb8a53629ad5
Revises: 277505822c77
Create Date: 2026-12-18 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "eb8a53629ad5"
down_revision: str | None = "277505822c77"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PREVIOUS = "Last archive member a bulk import handled; the next batch resumes after it"
_CURRENT = (
    "Where the job resumes: the last archive member a bulk import handled, or the ISO datetime "
    "the next chunk of a refresh's window starts at"
)


def upgrade() -> None:
    """Comment ``cursor`` as the resume point of a bulk import and of a refresh."""
    op.alter_column(
        "activity_ingestion_jobs",
        "cursor",
        existing_type=sa.String(length=500),
        existing_nullable=True,
        comment=_CURRENT,
        existing_comment=_PREVIOUS,
    )


def downgrade() -> None:
    """Restore the bulk-import-only comment on ``cursor``."""
    op.alter_column(
        "activity_ingestion_jobs",
        "cursor",
        existing_type=sa.String(length=500),
        existing_nullable=True,
        comment=_PREVIOUS,
        existing_comment=_CURRENT,
    )
