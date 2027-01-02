"""Store the daily training loads of every user by activity type

Adds ``training_load_day_types``, the load of each activity type of each local day of a user, written with the day's
``training_load_days`` row.

The days stored before it have a total only, which cannot be split afterwards. Every user whose days were computed goes
back to never computed: their series is computed from the activities when read, types included, until the
hourly training load sweep, which takes such users first, stores the types.

The downgrade drops the table. The users stay never computed until the sweep reaches them.

Revision ID: c5e80b7d2a49
Revises: d92f4c6a81b7
Create Date: 2026-12-31 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c5e80b7d2a49"
down_revision: str | None = "d92f4c6a81b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the loads by activity type and make every computed user never computed."""
    op.create_table(
        "training_load_day_types",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False, comment="User ID that the day belongs to"),
        sa.Column("date", sa.Date(), nullable=False, comment="Local date of the day"),
        sa.Column(
            "activity_type",
            sa.SmallInteger(),
            nullable=False,
            comment="Activity type code, as in activities.activity_type",
        ),
        sa.Column(
            "load",
            sa.Double(),
            nullable=False,
            comment="Sum of the training loads of the day's activities of the type",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "date", "activity_type", name="uq_training_load_day_types_user_date_type"),
    )
    op.execute(
        sa.text(
            "UPDATE training_load_computations SET computed_version = NULL, computed_at = NULL "
            "WHERE computed_version IS NOT NULL"
        )
    )


def downgrade() -> None:
    """Drop the loads by activity type."""
    op.drop_table("training_load_day_types")
