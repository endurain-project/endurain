"""Add the audit retention and the legal hold to the server settings

``audit_retention_days`` is how long the audit trail is kept (0 keeps everything) and ``audit_legal_hold`` stops its
pruning. An install gets 90 days and no hold, what the trail was kept for before they could be set.

The downgrade drops both columns, so the trail is kept for 90 days again, a hold included.

Revision ID: 6d1e9a4c7f25
Revises: 2f9b7e4c6d18
Create Date: 2026-12-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "6d1e9a4c7f25"
down_revision: str | None = "2f9b7e4c6d18"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the two settings and the range the database accepts."""
    op.add_column(
        "server_settings",
        sa.Column(
            "audit_retention_days",
            sa.Integer(),
            server_default=sa.text("90"),
            nullable=False,
            comment="Days after which the audit trail is pruned (0 - never)",
        ),
    )
    op.add_column(
        "server_settings",
        sa.Column(
            "audit_legal_hold",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Suspend all pruning of the audit trail (true - yes, false - no)",
        ),
    )
    op.create_check_constraint(
        "audit_retention_days_check",
        "server_settings",
        "audit_retention_days = 0 OR audit_retention_days BETWEEN 30 AND 3650",
    )


def downgrade() -> None:
    """Drop the two settings; the constraint goes with its column."""
    op.drop_column("server_settings", "audit_legal_hold")
    op.drop_column("server_settings", "audit_retention_days")
