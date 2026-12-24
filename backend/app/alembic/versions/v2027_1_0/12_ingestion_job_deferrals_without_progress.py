"""Count the rate-limit deferrals of an ingestion job without progress

A refresh that a provider keeps rate limiting was deferred again and again and never ended: a deferred job is not
idle to the stale-job sweep. Each deferral now adds one to ``deferrals_without_progress`` and each checkpoint sets it
back to 0, and a rate limit met once it reaches the limit fails the job with ``too_many_requests``. The column is
not null with a server default of 0, which PostgreSQL adds without rewriting the table; existing rows start at 0.

The downgrade drops the column.

Revision ID: a3e7c1d94b28
Revises: 07f858e6501c
Create Date: 2026-12-18 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3e7c1d94b28"
down_revision: str | None = "07f858e6501c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the count of an ingestion job's deferrals without progress."""
    op.add_column(
        "activity_ingestion_jobs",
        sa.Column(
            "deferrals_without_progress",
            sa.Integer(),
            nullable=False,
            server_default="0",
            comment="Rate-limit deferrals in a row since a refresh last recorded progress",
        ),
    )


def downgrade() -> None:
    """Drop the count of an ingestion job's deferrals without progress."""
    op.drop_column("activity_ingestion_jobs", "deferrals_without_progress")
