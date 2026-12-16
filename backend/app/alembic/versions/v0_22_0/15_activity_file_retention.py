"""Add the retention of original activity files to the server settings

``server_settings.activity_file_retention`` says how long the original activity files are kept (``forever``, the
default, ``days`` or ``none``) and ``activity_file_retention_days`` the age at which a file expires when it is
``days``. A partial index on ``activity_files (created_at, id)`` for the ``attached`` rows lets the daily expiry read
only the files that are old enough.

The downgrade drops the index, the constraints and the columns.

Revision ID: 4c9e1a7d3b68
Revises: 2b7e5f0c9d31
Create Date: 2026-11-28 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4c9e1a7d3b68"
down_revision: str | None = "2b7e5f0c9d31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the retention columns, their constraints and the expiry index."""
    op.add_column(
        "server_settings",
        sa.Column(
            "activity_file_retention",
            sa.String(length=10),
            server_default="forever",
            nullable=False,
            comment="How long original activity files are kept (forever, days, none)",
        ),
    )
    op.add_column(
        "server_settings",
        sa.Column(
            "activity_file_retention_days",
            sa.Integer(),
            server_default=sa.text("365"),
            nullable=False,
            comment="Days after which an original activity file is removed when retention is days",
        ),
    )
    op.create_check_constraint(
        "activity_file_retention_check", "server_settings", "activity_file_retention IN ('forever', 'days', 'none')"
    )
    op.create_check_constraint(
        "activity_file_retention_days_check", "server_settings", "activity_file_retention_days BETWEEN 1 AND 3650"
    )
    op.create_index(
        "ix_activity_files_attached_created_at",
        "activity_files",
        ["created_at", "id"],
        postgresql_where=sa.text("state = 'attached'"),
    )


def downgrade() -> None:
    """Drop the expiry index, the constraints and the retention columns."""
    op.drop_index("ix_activity_files_attached_created_at", table_name="activity_files")
    op.drop_constraint("activity_file_retention_days_check", "server_settings", type_="check")
    op.drop_constraint("activity_file_retention_check", "server_settings", type_="check")
    op.drop_column("server_settings", "activity_file_retention_days")
    op.drop_column("server_settings", "activity_file_retention")
