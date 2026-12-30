"""Add the training load settings of users

Adds ``training_load_settings``, one row per user: the sports with another method whose load is measured by heart
rate first. Every existing user gets a row with no sport, which keeps the default order of the methods.

The downgrade drops the table.

Revision ID: c4e8a1f6b370
Revises: b1f7c3a9d5e2
Create Date: 2026-12-17 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "c4e8a1f6b370"
down_revision: str | None = "b1f7c3a9d5e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the settings table and give every user a row."""
    op.create_table(
        "training_load_settings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False, comment="User ID that the settings belong to"),
        sa.Column(
            "heart_rate_first_sports",
            postgresql.ARRAY(sa.String(length=32)),
            server_default="{}",
            nullable=False,
            comment="Sports with another method whose training load is measured by heart rate first",
        ),
        sa.Column(
            "version",
            sa.Integer(),
            server_default="1",
            nullable=False,
            comment="Optimistic-concurrency counter, surfaced to clients as the ETag",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_training_load_settings_user_id", "training_load_settings", ["user_id"], unique=True)
    op.execute("INSERT INTO training_load_settings (id, user_id) SELECT gen_random_uuid(), id FROM users")


def downgrade() -> None:
    """Drop the settings table."""
    op.drop_index("ix_training_load_settings_user_id", table_name="training_load_settings")
    op.drop_table("training_load_settings")
