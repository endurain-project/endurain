"""Add the limits of an account and their server defaults

An administrator can limit how far back the detail of an account's activities is served, how much its activity media
takes and whether it imports history in bulk. ``server_settings`` gains the defaults, which limit nothing, so an
upgraded install behaves as before. ``users`` gains the same three columns, unset: an unset one follows the default.

The downgrade drops them.

Revision ID: c7e1b95d2f48
Revises: a4f2c8d17e36
Create Date: 2026-12-24 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7e1b95d2f48"
down_revision: str | None = "a4f2c8d17e36"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the defaults, which limit nothing, and the accounts' own values, unset."""
    op.add_column(
        "server_settings",
        sa.Column(
            "activity_detail_days",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
            comment="Days back an account's activity detail is served, unless the account has its own (0 - no limit)",
        ),
    )
    op.add_column(
        "server_settings",
        sa.Column(
            "media_quota_bytes",
            sa.BigInteger(),
            server_default=sa.text("0"),
            nullable=False,
            comment="Bytes an account's activity media may take, unless the account has its own (0 - no limit)",
        ),
    )
    op.add_column(
        "server_settings",
        sa.Column(
            "bulk_import_allowed",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
            comment="Whether an account may import in bulk, unless the account has its own (true - yes, false - no)",
        ),
    )
    op.create_check_constraint(
        "activity_detail_days_check", "server_settings", "activity_detail_days BETWEEN 0 AND 36500"
    )
    op.create_check_constraint("media_quota_bytes_check", "server_settings", "media_quota_bytes >= 0")
    op.add_column(
        "users",
        sa.Column(
            "activity_detail_days",
            sa.Integer(),
            nullable=True,
            comment="Days back the user's activity detail is served (0 - no limit, NULL - the server default)",
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "media_quota_bytes",
            sa.BigInteger(),
            nullable=True,
            comment="Bytes the user's activity media may take (0 - no limit, NULL - the server default)",
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "bulk_import_allowed",
            sa.Boolean(),
            nullable=True,
            comment="Whether the user may import in bulk (true - yes, false - no, NULL - the server default)",
        ),
    )


def downgrade() -> None:
    """Drop the accounts' own values and the defaults."""
    op.drop_column("users", "bulk_import_allowed")
    op.drop_column("users", "media_quota_bytes")
    op.drop_column("users", "activity_detail_days")
    op.drop_constraint("media_quota_bytes_check", "server_settings", type_="check")
    op.drop_constraint("activity_detail_days_check", "server_settings", type_="check")
    op.drop_column("server_settings", "bulk_import_allowed")
    op.drop_column("server_settings", "media_quota_bytes")
    op.drop_column("server_settings", "activity_detail_days")
