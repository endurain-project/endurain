"""Reach a geocoding service under a path, and name the header it reads its API key from

``server_settings`` gains ``geocoding_path``, what comes before ``/reverse``, and ``geocoding_api_key_header``. Both
start unset, so an existing install calls the same address and sends no key it did not send before.

The downgrade drops them.

Revision ID: b6d2f9a4e318
Revises: e8a5c2f71d64
Create Date: 2026-12-24 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b6d2f9a4e318"
down_revision: str | None = "e8a5c2f71d64"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the path and the header name, unset."""
    op.add_column(
        "server_settings",
        sa.Column(
            "geocoding_path",
            sa.String(length=255),
            nullable=True,
            comment="Path of the geocoding service before /reverse (NULL - none)",
        ),
    )
    op.add_column(
        "server_settings",
        sa.Column(
            "geocoding_api_key_header",
            sa.String(length=100),
            nullable=True,
            comment="Header a Nominatim or Photon service reads the API key from (NULL - no key is sent)",
        ),
    )


def downgrade() -> None:
    """Drop the path and the header name."""
    op.drop_column("server_settings", "geocoding_api_key_header")
    op.drop_column("server_settings", "geocoding_path")
