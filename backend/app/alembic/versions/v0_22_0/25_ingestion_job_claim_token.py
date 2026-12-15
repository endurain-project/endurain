"""Fence the writes of an ingestion job's claimant with a claim token

A worker claims an ingestion job by moving it to ``processing``, and another worker may claim it again once the
claim's lease has expired. The first worker, slow but alive, could then still record progress on the job, release it
or complete it. Every claim now stores a fresh token in ``claim_token`` and every later write of the claimant names
it, so a write by a worker that lost its claim changes nothing.

The column is nullable and has no default, so adding it does not rewrite the table. Existing rows keep NULL: a job
claimed before the upgrade gets a token when it is claimed again.

Revision ID: c04c1a80a2ee
Revises: 9afd65316723
Create Date: 2026-12-14 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c04c1a80a2ee"
down_revision: str | None = "9afd65316723"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the claim token of an ingestion job."""
    op.add_column(
        "activity_ingestion_jobs",
        sa.Column(
            "claim_token",
            sa.Uuid(),
            nullable=True,
            comment="Token of the latest claim; a claimant's writes must name it",
        ),
    )


def downgrade() -> None:
    """Drop the claim token of an ingestion job."""
    op.drop_column("activity_ingestion_jobs", "claim_token")
