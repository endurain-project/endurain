"""Add the date and time formats a user reads dates in

``users`` gains ``date_format`` and ``time_format``. Both are null for every existing account, which keeps showing
dates and times the way the user's language writes them.

The downgrade drops them.

Revision ID: 6f1c3a9e7d24
Revises: b3d8f60a271e
Create Date: 2026-12-28 17:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "6f1c3a9e7d24"
down_revision: str | None = "b3d8f60a271e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the formats, unset."""
    op.add_column(
        "users",
        sa.Column(
            "date_format",
            sa.String(length=20),
            nullable=True,
            comment="User date format (day_first, month_first, iso), null follows the language",
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "time_format",
            sa.String(length=20),
            nullable=True,
            comment="User time format (12_hour, 24_hour), null follows the language",
        ),
    )


def downgrade() -> None:
    """Drop the formats."""
    op.drop_column("users", "time_format")
    op.drop_column("users", "date_format")
