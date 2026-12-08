"""Add activity kudos and comments

``activity_kudos`` holds one user's kudos on an activity (one per user and activity, never the owner's own) and
``activity_comments`` holds the plain-text comments on an activity. Both copy the activity's owner at insert, so the
interactions between two users are removed by one indexed delete, and both cascade with the activity and either user.

The downgrade drops both tables and their indexes.

Revision ID: 4dd2f2f9eaa0
Revises: c3d8f1a6b2e9
Create Date: 2026-12-08 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4dd2f2f9eaa0"
down_revision: str | None = "c3d8f1a6b2e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create ``activity_kudos`` and ``activity_comments`` with their indexes."""
    op.create_table(
        "activity_kudos",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "activity_id",
            sa.Uuid(),
            sa.ForeignKey("activities.id", ondelete="CASCADE"),
            nullable=False,
            comment="Activity ID that the kudos was given to",
        ),
        sa.Column(
            "activity_owner_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            comment="User ID that owns the activity, copied from the activity when the kudos was given",
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            comment="User ID that gave the kudos",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="When the kudos was given",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("activity_id", "user_id", name="uq_activity_kudos_activity_user"),
        sa.CheckConstraint("user_id <> activity_owner_id", name="ck_activity_kudos_not_owner"),
    )
    op.create_index("ix_activity_kudos_activity_created", "activity_kudos", ["activity_id", "created_at", "id"])
    op.create_index("ix_activity_kudos_owner_user", "activity_kudos", ["activity_owner_id", "user_id"])
    op.create_index("ix_activity_kudos_user_id", "activity_kudos", ["user_id"])
    op.create_table(
        "activity_comments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "activity_id",
            sa.Uuid(),
            sa.ForeignKey("activities.id", ondelete="CASCADE"),
            nullable=False,
            comment="Activity ID that the comment was left on",
        ),
        sa.Column(
            "activity_owner_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            comment="User ID that owns the activity, copied from the activity when the comment was left",
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            comment="User ID that wrote the comment",
        ),
        sa.Column(
            "body",
            sa.String(length=1000),
            nullable=False,
            comment="Plain-text comment body, 1 to 1000 characters, stored as written",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="When the comment was left",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_activity_comments_activity_created", "activity_comments", ["activity_id", "created_at", "id"])
    op.create_index("ix_activity_comments_owner_user", "activity_comments", ["activity_owner_id", "user_id"])
    op.create_index("ix_activity_comments_user_id", "activity_comments", ["user_id"])


def downgrade() -> None:
    """Drop the indexes and the tables."""
    op.drop_index("ix_activity_comments_user_id", table_name="activity_comments")
    op.drop_index("ix_activity_comments_owner_user", table_name="activity_comments")
    op.drop_index("ix_activity_comments_activity_created", table_name="activity_comments")
    op.drop_table("activity_comments")
    op.drop_index("ix_activity_kudos_user_id", table_name="activity_kudos")
    op.drop_index("ix_activity_kudos_owner_user", table_name="activity_kudos")
    op.drop_index("ix_activity_kudos_activity_created", table_name="activity_kudos")
    op.drop_table("activity_kudos")
