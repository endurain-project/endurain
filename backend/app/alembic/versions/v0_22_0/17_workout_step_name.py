"""Add the name an activity's own workout step carries

``activity_workout_steps.name`` holds the text the workout's author typed for the step, kept on the activity's own step
instead of the global exercise-title table, so it follows the activity's visibility. Existing rows hold no name; the
v0.22 reprocess walk fills it from each retained file.

The downgrade drops the column.

Revision ID: 5a3c8e1f7d24
Revises: 7e2b4d9a1c56
Create Date: 2026-11-28 00:00:02.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5a3c8e1f7d24"
down_revision: str | None = "7e2b4d9a1c56"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the nullable name column."""
    op.add_column(
        "activity_workout_steps",
        sa.Column("name", sa.String(length=250), nullable=True, comment="Workout step name, plain text from the file"),
    )


def downgrade() -> None:
    """Drop the name column."""
    op.drop_column("activity_workout_steps", "name")
