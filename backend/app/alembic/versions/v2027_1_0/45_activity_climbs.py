"""Add the climbs of climbing activities

Adds ``activity_climbs``: the climbs a file records, each with its grade and result. A data migration (id 29) corrects
the activities stored as a workout before their sport had a type, or before the name their file gives it was known, and
stores their climbs, with the API open. It is registered pending when a workout or a multisport activity exists, and
executed on a database without any, such as a new install.

The downgrade deletes the migration row, then drops the table. An activity stored as one of the new types keeps it.

Revision ID: 3e8b5f1c9d47
Revises: 9b3e6d14a7c2
Create Date: 2026-12-26 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "3e8b5f1c9d47"
down_revision: str | None = "9b3e6d14a7c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The ``migrations`` row of the data migration that corrects the types of activities stored as a workout.
_WORKOUT_TYPES_MIGRATION_ID = 29


def upgrade() -> None:
    """Create the climbs table and register the data migration that corrects the activities stored as a workout."""
    op.create_table(
        "activity_climbs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("activity_id", sa.Uuid(), nullable=False, comment="Activity the climb belongs to"),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=False, comment="When the climb started"),
        sa.Column(
            "duration",
            sa.Numeric(precision=20, scale=10),
            nullable=True,
            comment="Timed seconds of the climb; NULL when the file gives none",
        ),
        sa.Column(
            "grade_scale",
            sa.SmallInteger(),
            nullable=True,
            comment="FIT climb_grading_scale code of the grade's scale; NULL when unknown",
        ),
        sa.Column(
            "grade_code",
            sa.SmallInteger(),
            nullable=True,
            comment="FIT code of the grade within its scale; NULL when ungraded",
        ),
        sa.Column(
            "completed",
            sa.Boolean(),
            nullable=True,
            comment="Whether the climb was completed; NULL when not recorded",
        ),
        sa.Column("sent", sa.Boolean(), nullable=True, comment="Whether the climb was sent; NULL when not recorded"),
        sa.Column("falls", sa.Integer(), nullable=True, comment="Falls during the climb; NULL when not recorded"),
        sa.ForeignKeyConstraint(["activity_id"], ["activities.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_activity_climbs_activity_id", "activity_climbs", ["activity_id"])
    # 10 is a workout, 48 a multisport activity, whose legs may be workouts.
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v2027.1.0', 'Correct the types of activities stored as a workout', "
            "NOT EXISTS (SELECT 1 FROM activities WHERE activity_type IN (10, 48))"
        ).bindparams(id=_WORKOUT_TYPES_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the data migration row, then drop the climbs table."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_WORKOUT_TYPES_MIGRATION_ID))
    op.drop_index("ix_activity_climbs_activity_id", table_name="activity_climbs")
    op.drop_table("activity_climbs")
