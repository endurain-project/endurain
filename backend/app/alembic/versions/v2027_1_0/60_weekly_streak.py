"""Add the weekly streak settings and the switch that shares the streak

Adds ``users_streak_settings``, one row per user: whether a week counts days with an activity or activities, how many it
needs and the activity types that count. Every existing user gets a row that needs one day a week and counts every
type.

``users_privacy_settings`` gains ``streak_shared`` and ``server_settings`` gains ``default_streak_shared``, the value a
new account starts with. Both are off, so nobody's streak is shown to others until its owner chooses to.

The downgrade drops the table and both columns.

Revision ID: 5b7e2d9c4a16
Revises: a3d94f7c1b28
Create Date: 2026-12-30 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "5b7e2d9c4a16"
down_revision: str | None = "a3d94f7c1b28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the settings table, give every user a row and add the switches, off."""
    op.create_table(
        "users_streak_settings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False, comment="User ID that the settings belong to"),
        sa.Column(
            "target_unit",
            sa.String(length=20),
            server_default="days",
            nullable=False,
            comment="What the weekly target counts (days, activities)",
        ),
        sa.Column(
            "min_per_week",
            sa.SmallInteger(),
            server_default="1",
            nullable=False,
            comment="Days with an activity, or activities, that a week needs to keep the weekly streak",
        ),
        sa.Column(
            "activity_types",
            postgresql.ARRAY(sa.SmallInteger()),
            server_default="{}",
            nullable=False,
            comment="Activity types that count towards the streak; empty when every type counts",
        ),
        sa.Column(
            "version",
            sa.Integer(),
            server_default="1",
            nullable=False,
            comment="Optimistic-concurrency counter, surfaced to clients as the ETag",
        ),
        sa.CheckConstraint(
            "(target_unit = 'days' AND min_per_week BETWEEN 1 AND 7) "
            "OR (target_unit = 'activities' AND min_per_week BETWEEN 1 AND 21)",
            name="ck_users_streak_settings_target",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_users_streak_settings_user_id", "users_streak_settings", ["user_id"], unique=True)
    op.execute("INSERT INTO users_streak_settings (id, user_id) SELECT gen_random_uuid(), id FROM users")
    op.add_column(
        "users_privacy_settings",
        sa.Column(
            "streak_shared",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Show others the weekly streak on the profile",
        ),
    )
    op.add_column(
        "server_settings",
        sa.Column(
            "default_streak_shared",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Whether a new account shows others its weekly streak (true - yes, false - no)",
        ),
    )


def downgrade() -> None:
    """Drop the switches and the settings table."""
    op.drop_column("server_settings", "default_streak_shared")
    op.drop_column("users_privacy_settings", "streak_shared")
    op.drop_index("ix_users_streak_settings_user_id", table_name="users_streak_settings")
    op.drop_table("users_streak_settings")
