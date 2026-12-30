"""Mark the efforts whose heart rate the cleaning refused

Adds ``training_activity_efforts.hr_rejected``: the samples hold heart-rate readings, but too little of their time is
usable, so the load is never measured by heart rate, not even from the summary's average. A rejected effort has no
histogram, which a check constraint holds. Existing efforts are marked as not rejected.

The downgrade drops the constraint and the column.

Revision ID: d7a2f9c4b813
Revises: c4e8a1f6b370
Create Date: 2026-12-18 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d7a2f9c4b813"
down_revision: str | None = "c4e8a1f6b370"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the rejected heart-rate flag and the constraint that a rejected effort has no histogram."""
    op.add_column(
        "training_activity_efforts",
        sa.Column(
            "hr_rejected",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Whether the heart-rate readings were refused as too little usable time; then hr_seconds is NULL",
        ),
    )
    op.create_check_constraint(
        "ck_training_activity_efforts_hr_rejected_without_histogram",
        "training_activity_efforts",
        "NOT hr_rejected OR hr_seconds IS NULL",
    )


def downgrade() -> None:
    """Drop the constraint and the rejected heart-rate flag."""
    op.drop_constraint(
        "ck_training_activity_efforts_hr_rejected_without_histogram", "training_activity_efforts", type_="check"
    )
    op.drop_column("training_activity_efforts", "hr_rejected")
