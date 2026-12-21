"""Store the daily training loads of every user and whether they are current

Adds ``training_load_days``, the load of each local day of a user, which the daily series reads in place of the
activities, and ``training_load_computations``, one row per user that counts the changes of what the loads read
(``requested_version``) and the count the stored days were computed at (``computed_version``).

A user without an activity starts current, with no day. A user with activities starts never computed: the hourly
training load sweep computes the days of such users before any other, and until then their series is measured from the
activities as each is read.

The downgrade drops both tables.

Revision ID: d4a9e2c7f135
Revises: c6f1b8e3a924
Create Date: 2026-12-21 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4a9e2c7f135"
down_revision: str | None = "c6f1b8e3a924"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the daily loads and their computations, a row per user."""
    op.create_table(
        "training_load_days",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False, comment="User ID that the day belongs to"),
        sa.Column("date", sa.Date(), nullable=False, comment="Local date of the day"),
        sa.Column("load", sa.Double(), nullable=False, comment="Sum of the training loads of the day's activities"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "date", name="uq_training_load_days_user_date"),
    )
    op.create_table(
        "training_load_computations",
        sa.Column("user_id", sa.Uuid(), nullable=False, comment="User ID whose daily training loads the row tracks"),
        sa.Column(
            "requested_version",
            sa.BigInteger(),
            server_default="1",
            nullable=False,
            comment="Counts the changes of what the user's training loads read",
        ),
        sa.Column(
            "computed_version",
            sa.BigInteger(),
            nullable=True,
            comment="requested_version the stored daily loads were computed at; NULL before the first recompute",
        ),
        sa.Column(
            "computed_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the stored daily loads were last computed; NULL before the first recompute",
        ),
        sa.CheckConstraint(
            "(computed_version IS NULL) = (computed_at IS NULL)",
            name="ck_training_load_computations_computed_together",
        ),
        sa.CheckConstraint(
            "computed_version IS NULL OR computed_version <= requested_version",
            name="ck_training_load_computations_computed_not_ahead",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.execute(
        sa.text(
            "INSERT INTO training_load_computations (user_id, requested_version, computed_version, computed_at) "
            "SELECT users.id, 1, "
            "CASE WHEN owns.user_id IS NULL THEN 1 END, CASE WHEN owns.user_id IS NULL THEN now() END "
            "FROM users LEFT JOIN (SELECT DISTINCT user_id FROM activities) AS owns ON owns.user_id = users.id"
        )
    )


def downgrade() -> None:
    """Drop the computations and the daily loads."""
    op.drop_table("training_load_computations")
    op.drop_table("training_load_days")
