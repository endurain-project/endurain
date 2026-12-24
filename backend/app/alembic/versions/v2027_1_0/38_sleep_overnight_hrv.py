"""Store a night's average heart rate variability

Adds ``health_sleep.overnight_hrv_ms``, the average HRV of the night (rMSSD) in milliseconds. The stored nights have
none.

The downgrade drops the column and its values.

Revision ID: 2b6f8d3c9e51
Revises: c4e7a1d95f38
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2b6f8d3c9e51"
down_revision: str | None = "c4e7a1d95f38"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the overnight HRV."""
    op.add_column(
        "health_sleep",
        sa.Column(
            "overnight_hrv_ms",
            sa.Numeric(precision=5, scale=1),
            nullable=True,
            comment="Average overnight heart rate variability (rMSSD) in milliseconds",
        ),
    )


def downgrade() -> None:
    """Drop the overnight HRV."""
    op.drop_column("health_sleep", "overnight_hrv_ms")
