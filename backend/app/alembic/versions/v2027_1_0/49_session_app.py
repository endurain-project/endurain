"""Record which app a session was signed in with

``users_sessions`` gains ``app_id``, the reverse-domain name of the app, and ``app_name``, the name the app gave
itself. A web session is Endurain's web app. A mobile session that came through a custom-scheme redirect address is the
app that scheme names. Nothing tells which app the other sessions belong to, so they stay null until the next sign-in.

The downgrade drops both columns.

Revision ID: d41c7a9e5f20
Revises: b27d5e90c6a3
Create Date: 2026-12-28 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d41c7a9e5f20"
down_revision: str | None = "b27d5e90c6a3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the columns and name the app of the sessions that tell it."""
    op.add_column(
        "users_sessions",
        sa.Column(
            "app_id",
            sa.String(length=255),
            nullable=True,
            comment="Reverse-domain name of the app the session was signed in with, as the app claims it",
        ),
    )
    op.add_column(
        "users_sessions",
        sa.Column("app_name", sa.String(length=100), nullable=True, comment="Name the app gave itself at the sign-in"),
    )

    sessions = sa.table(
        "users_sessions",
        sa.column("client_type", sa.String),
        sa.column("app_redirect_uri", sa.String),
        sa.column("app_id", sa.String),
    )
    op.execute(sessions.update().where(sessions.c.client_type == "web").values(app_id="com.endurain.web"))
    scheme = sa.func.lower(sa.func.split_part(sessions.c.app_redirect_uri, ":", 1))
    op.execute(
        sessions.update()
        .where(
            sessions.c.client_type == "mobile",
            sessions.c.app_redirect_uri.is_not(None),
            scheme.regexp_match(r"^[a-z][a-z0-9-]*(\.[a-z0-9-]+)+$"),
            sa.func.length(scheme) <= 255,
        )
        .values(app_id=scheme)
    )


def downgrade() -> None:
    """Drop the columns."""
    op.drop_column("users_sessions", "app_name")
    op.drop_column("users_sessions", "app_id")
