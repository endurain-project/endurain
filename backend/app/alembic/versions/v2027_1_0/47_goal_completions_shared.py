"""Add whether a user shows others that an activity completed a goal

``users_privacy_settings`` gains ``goal_completions_shared``. It is off for every account, since goals were visible to
their owner only.

The downgrade drops it.

Revision ID: 4c9a7e2f5b81
Revises: fe77da164f5d
Create Date: 2026-12-27 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4c9a7e2f5b81"
down_revision: str | None = "fe77da164f5d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the setting, off."""
    op.add_column(
        "users_privacy_settings",
        sa.Column(
            "goal_completions_shared",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Show others which activities completed a goal",
        ),
    )


def downgrade() -> None:
    """Drop the setting."""
    op.drop_column("users_privacy_settings", "goal_completions_shared")
