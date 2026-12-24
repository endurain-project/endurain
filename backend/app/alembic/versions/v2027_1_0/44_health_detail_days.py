"""Add how far back the health data of an account is served

An administrator can limit how many days back an account's health records are served. ``server_settings`` gains the
default, which limits nothing, so an upgraded install behaves as before. ``users`` gains the same column, unset: an
unset one follows the default.

The downgrade drops both.

Revision ID: 9b3e6d14a7c2
Revises: 5d1f8a3c6e90
Create Date: 2026-12-24 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9b3e6d14a7c2"
down_revision: str | None = "5d1f8a3c6e90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the default, which limits nothing, and the accounts' own value, unset."""
    op.add_column(
        "server_settings",
        sa.Column(
            "health_detail_days",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
            comment="Days back an account's health data is served, unless the account has its own (0 - no limit)",
        ),
    )
    op.create_check_constraint("health_detail_days_check", "server_settings", "health_detail_days BETWEEN 0 AND 36500")
    op.add_column(
        "users",
        sa.Column(
            "health_detail_days",
            sa.Integer(),
            nullable=True,
            comment="Days back the user's health data is served (0 - no limit, NULL - the server default)",
        ),
    )


def downgrade() -> None:
    """Drop the accounts' own value and the default."""
    op.drop_column("users", "health_detail_days")
    op.drop_constraint("health_detail_days_check", "server_settings", type_="check")
    op.drop_column("server_settings", "health_detail_days")
