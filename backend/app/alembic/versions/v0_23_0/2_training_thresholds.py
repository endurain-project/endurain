"""Record training thresholds per sport and date, and move the max heart rate into them

Adds ``training_thresholds``: an athlete's max, resting and threshold heart rate, FTP, threshold pace and CSS,
each dated by the day it takes effect and either for all sports or for one. The max heart rate the user
profile held moves into it as a value for all sports, dated the day the account was created, and the
``users.max_heart_rate`` column is dropped.

The downgrade adds the column back with each user's latest max heart rate for all sports and drops the table,
losing every other threshold value.

Revision ID: 565e01f0f74e
Revises: 3f6b2d8a9c41
Create Date: 2026-12-16 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "565e01f0f74e"
down_revision: str | None = "3f6b2d8a9c41"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the training thresholds, move each user's max heart rate into them and drop the user column."""
    op.create_table(
        "training_thresholds",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False, comment="User ID that the threshold belongs to"),
        sa.Column(
            "metric",
            sa.String(length=32),
            nullable=False,
            comment="Threshold metric (max_hr, resting_hr, threshold_hr, ftp, threshold_pace, css)",
        ),
        sa.Column(
            "sport",
            sa.String(length=32),
            nullable=True,
            comment="Sport the threshold is specific to; NULL for all sports",
        ),
        sa.Column(
            "value",
            sa.Integer(),
            nullable=False,
            comment="Value in the metric's unit: bpm (heart rates), W (ftp), s/km (threshold_pace), s/100m (css)",
        ),
        sa.Column("effective_from", sa.Date(), nullable=False, comment="First day the value applies"),
        sa.Column(
            "version",
            sa.Integer(),
            server_default="1",
            nullable=False,
            comment="Optimistic-concurrency counter, surfaced to clients as the ETag",
        ),
        sa.CheckConstraint(
            "metric IN ('max_hr', 'resting_hr', 'threshold_hr', 'ftp', 'threshold_pace', 'css')",
            name="ck_training_thresholds_metric",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_training_thresholds_user_id", "training_thresholds", ["user_id"])
    op.create_index(
        "uq_training_thresholds_sport",
        "training_thresholds",
        ["user_id", "metric", "sport", "effective_from"],
        unique=True,
        postgresql_where=sa.text("sport IS NOT NULL"),
    )
    op.create_index(
        "uq_training_thresholds_all_sports",
        "training_thresholds",
        ["user_id", "metric", "effective_from"],
        unique=True,
        postgresql_where=sa.text("sport IS NULL"),
    )
    op.execute(
        """
        INSERT INTO training_thresholds (id, user_id, metric, sport, value, effective_from, version)
        SELECT gen_random_uuid(), id, 'max_hr', NULL, max_heart_rate, COALESCE(created_at::date, CURRENT_DATE), 1
        FROM users
        WHERE max_heart_rate IS NOT NULL
        """
    )
    op.drop_column("users", "max_heart_rate")


def downgrade() -> None:
    """Add the user max heart rate back from the latest value for all sports and drop the training thresholds."""
    op.add_column(
        "users",
        sa.Column("max_heart_rate", sa.Integer(), nullable=True, comment="User maximum heart rate (bpm)"),
    )
    op.execute(
        """
        UPDATE users u
        SET max_heart_rate = latest.value
        FROM (
            SELECT DISTINCT ON (user_id) user_id, value
            FROM training_thresholds
            WHERE metric = 'max_hr' AND sport IS NULL
            ORDER BY user_id, effective_from DESC
        ) AS latest
        WHERE latest.user_id = u.id
        """
    )
    op.drop_index("uq_training_thresholds_all_sports", table_name="training_thresholds")
    op.drop_index("uq_training_thresholds_sport", table_name="training_thresholds")
    op.drop_index("ix_training_thresholds_user_id", table_name="training_thresholds")
    op.drop_table("training_thresholds")
