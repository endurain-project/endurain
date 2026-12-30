"""Add the switch that leaves an activity out of the detected training thresholds

``activities`` gains ``excluded_from_thresholds``. It is off for every stored activity, so the thresholds detected from
them stay as they are.

The downgrade drops the column.

Revision ID: c7a15e2b9d40
Revises: 9e4c1a7f3d52
Create Date: 2026-12-30 21:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7a15e2b9d40"
down_revision: str | None = "9e4c1a7f3d52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the switch, off."""
    op.add_column(
        "activities",
        sa.Column(
            "excluded_from_thresholds",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Whether the owner leaves the activity out of the detected training thresholds",
        ),
    )


def downgrade() -> None:
    """Drop the switch."""
    op.drop_column("activities", "excluded_from_thresholds")
