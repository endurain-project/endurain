"""Allow one open date-range refresh per user and provider

A date-range activity sync that is still open blocks a second one for the same user and provider: a partial unique
index decides it, as the one on the open bulk import does. Earlier releases let a user start several, so the upgrade
first closes the duplicates. Per user and provider it keeps the open range refresh created last (the highest id
breaking a tie) and fails the others as the stale-job sweep fails a job: ``processing_failed``, no staged key, closed
now. A default-window refresh has no ``window_start`` and is not covered.

The downgrade drops the index only; the jobs the upgrade failed stay failed.

Revision ID: 07f858e6501c
Revises: eb8a53629ad5
Create Date: 2026-12-18 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "07f858e6501c"
down_revision: str | None = "eb8a53629ad5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "uq_activity_ingestion_jobs_user_provider_open_range_refresh"
_OPEN_RANGE_REFRESH = "kind = 'refresh' AND window_start IS NOT NULL AND completed_at IS NULL"


def upgrade() -> None:
    """Fail all but the newest open range refresh of each user and provider, then create the unique index."""
    op.execute(
        sa.text(
            """
            UPDATE activity_ingestion_jobs AS older
            SET status = 'failed',
                error_code = 'processing_failed',
                staged_key = NULL,
                updated_at = now(),
                completed_at = now()
            WHERE older.kind = 'refresh'
              AND older.window_start IS NOT NULL
              AND older.completed_at IS NULL
              AND EXISTS (
                SELECT 1
                FROM activity_ingestion_jobs AS newer
                WHERE newer.user_id = older.user_id
                  AND newer.provider = older.provider
                  AND newer.kind = 'refresh'
                  AND newer.window_start IS NOT NULL
                  AND newer.completed_at IS NULL
                  AND (newer.created_at, newer.id) > (older.created_at, older.id)
              )
            """
        )
    )
    op.create_index(
        _INDEX,
        "activity_ingestion_jobs",
        ["user_id", "provider"],
        unique=True,
        postgresql_where=sa.text(_OPEN_RANGE_REFRESH),
    )


def downgrade() -> None:
    """Drop the unique index."""
    op.drop_index(_INDEX, table_name="activity_ingestion_jobs")
