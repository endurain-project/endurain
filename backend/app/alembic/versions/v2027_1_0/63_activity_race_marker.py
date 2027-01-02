"""Add whether an activity was a race

``activities`` gains ``is_race``: true for a race, false for an activity that was not one and null when its owner has
not said, which is what every stored activity gets.

The downgrade drops the column, and the owners' answers with it.

Revision ID: d92f4c6a81b7
Revises: c7a15e2b9d40
Create Date: 2026-12-31 19:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d92f4c6a81b7"
down_revision: str | None = "c7a15e2b9d40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the marker, unset."""
    op.add_column(
        "activities",
        sa.Column(
            "is_race",
            sa.Boolean(),
            nullable=True,
            comment="Whether the activity was a race; null when the owner has not said",
        ),
    )


def downgrade() -> None:
    """Drop the marker."""
    op.drop_column("activities", "is_race")
