"""Add the switch of the scheduled import of the users' bulk-import folders to the server settings

``bulk_import_folder_scan_enabled`` is off for every install: the scan removes the files it imports from the folders,
so an administrator has to ask for it.

The downgrade drops the column.

Revision ID: 4b9d1f6c2e85
Revises: 7e2f4b8d6a13
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4b9d1f6c2e85"
down_revision: str | None = "7e2f4b8d6a13"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the switch, off."""
    op.add_column(
        "server_settings",
        sa.Column(
            "bulk_import_folder_scan_enabled",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Import the files in the users' bulk-import folders on a schedule (true - yes, false - no)",
        ),
    )


def downgrade() -> None:
    """Drop the switch."""
    op.drop_column("server_settings", "bulk_import_folder_scan_enabled")
