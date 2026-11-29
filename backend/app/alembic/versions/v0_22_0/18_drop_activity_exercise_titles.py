"""Drop the global exercise-title table

``activity_exercise_titles`` held one row per FIT exercise code pair, written by whichever file carried the pair first
and shown to every user. Exercise labels now come from the FIT profile and a step's own name lives on the activity's
workout step, so the table has no reader or writer left.

The downgrade recreates the table empty, with the columns and the unique constraint the baseline gave it.

Revision ID: d1e7a39f5c80
Revises: 5a3c8e1f7d24
Create Date: 2026-11-29 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d1e7a39f5c80"
down_revision: str | None = "5a3c8e1f7d24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop the table."""
    op.drop_table("activity_exercise_titles")


def downgrade() -> None:
    """Recreate the empty table."""
    op.create_table(
        "activity_exercise_titles",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("exercise_category", sa.Integer(), nullable=False, comment="Exercise category"),
        sa.Column("exercise_name", sa.Integer(), nullable=False, comment="Exercise name ID"),
        sa.Column("wkt_step_name", sa.String(length=250), nullable=False, comment="WKT step name (may include spaces)"),
        sa.UniqueConstraint("exercise_category", "exercise_name", name="uq_activity_exercise_titles_category_name"),
    )
