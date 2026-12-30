"""Add the switch that turns the weekly streak on

``users_streak_settings`` gains ``enabled``. It is off for every user, so nobody sees a streak until they turn it on.

The downgrade drops the column.

Revision ID: 9e4c1a7f3d52
Revises: 5b7e2d9c4a16
Create Date: 2026-12-30 19:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9e4c1a7f3d52"
down_revision: str | None = "5b7e2d9c4a16"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the switch, off."""
    op.add_column(
        "users_streak_settings",
        sa.Column(
            "enabled",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Whether the user keeps a weekly streak (true - yes, false - no)",
        ),
    )


def downgrade() -> None:
    """Drop the switch."""
    op.drop_column("users_streak_settings", "enabled")
