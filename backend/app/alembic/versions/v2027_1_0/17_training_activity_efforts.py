"""Add the training effort of activities

Adds ``training_activity_efforts``: what an activity's samples say about how hard it was, whatever the athlete's
thresholds (the seconds held at each heart rate and the grade-adjusted moving speed). A data migration (id 25)
computes the effort of the activities stored before it, with the API open: an activity only has no training load
until then. The migration is registered pending when a samples row exists, and executed on a database without any,
such as a new install.

The downgrade deletes the migration row, then drops the index and the table.

Revision ID: 932afd5768c9
Revises: 94c6d99533e0
Create Date: 2026-12-16 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "932afd5768c9"
down_revision: str | None = "94c6d99533e0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The ``migrations`` row of the data migration that computes the efforts of the stored activities.
_TRAINING_EFFORTS_MIGRATION_ID = 25


def upgrade() -> None:
    """Create the training efforts table and register the data migration that fills it."""
    op.create_table(
        "training_activity_efforts",
        sa.Column("activity_id", sa.Uuid(), nullable=False, comment="Activity the effort belongs to"),
        sa.Column("user_id", sa.Uuid(), nullable=False, comment="User ID that the activity belongs to"),
        sa.Column(
            "hr_min_bpm",
            sa.Integer(),
            nullable=True,
            comment="Lowest heart rate of hr_seconds, in bpm; NULL when the activity has no heart-rate time",
        ),
        sa.Column(
            "hr_seconds",
            postgresql.ARRAY(sa.REAL()),
            nullable=True,
            comment="Seconds held at each whole bpm from hr_min_bpm up; NULL when the activity has no heart-rate time",
        ),
        sa.Column(
            "graded_speed",
            sa.Double(),
            nullable=True,
            comment="Grade-adjusted moving speed in m/s; NULL when the activity has no moving speed samples",
        ),
        sa.Column(
            "effort_version",
            sa.SmallInteger(),
            nullable=False,
            comment="Version of the algorithm that computed the row",
        ),
        sa.CheckConstraint(
            "(hr_min_bpm IS NULL) = (hr_seconds IS NULL)", name="ck_training_activity_efforts_hr_together"
        ),
        sa.ForeignKeyConstraint(["activity_id"], ["activities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("activity_id"),
    )
    op.create_index("ix_training_activity_efforts_user_id", "training_activity_efforts", ["user_id"])
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v2027.1.0', 'Compute the training effort of the activities stored before it', "
            "NOT EXISTS (SELECT 1 FROM activity_samples)"
        ).bindparams(id=_TRAINING_EFFORTS_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the data migration row, then drop the training efforts table."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_TRAINING_EFFORTS_MIGRATION_ID))
    op.drop_index("ix_training_activity_efforts_user_id", table_name="training_activity_efforts")
    op.drop_table("training_activity_efforts")
