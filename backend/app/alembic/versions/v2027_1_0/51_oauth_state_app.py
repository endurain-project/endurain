"""Record which web app started a single sign-on login

``oauth_states`` gains ``app_id`` and ``app_name``, the app a browser login names. The provider's callback creates the
session and has only the state, so the state carries them there. A login that is under way during the upgrade named no
app, so both stay null. No column has a default, so PostgreSQL rewrites no row.

The downgrade drops both columns.

Revision ID: a3f81c6e4d27
Revises: 6e8b30f2c9d7
Create Date: 2026-12-28 17:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3f81c6e4d27"
down_revision: str | None = "6e8b30f2c9d7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the columns."""
    op.add_column(
        "oauth_states",
        sa.Column(
            "app_id",
            sa.String(length=255),
            nullable=True,
            comment="Reverse-domain name of the web app that started a login, as the app claims it",
        ),
    )
    op.add_column(
        "oauth_states",
        sa.Column(
            "app_name",
            sa.String(length=100),
            nullable=True,
            comment="Name the web app that started a login gave itself",
        ),
    )


def downgrade() -> None:
    """Drop the columns."""
    op.drop_column("oauth_states", "app_name")
    op.drop_column("oauth_states", "app_id")
