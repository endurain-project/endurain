"""Move the Strava and Garmin Connect data into tables of their own

``users_integrations`` held every provider's data on one row versioned for ``PUT /strava/client``, so a token
refresh or a gear sync setting staled the version a client read before setting its Strava application. The row is
split into three tables, each owned by its provider:

- ``strava_clients``: the Strava application (client id and secret) and its version, the only row a client edits.
- ``strava_links``: the Strava tokens, their expiry, the revocation time and the gear sync setting, unversioned.
- ``garmin_links``: the Garmin Connect token and the gear sync setting, unversioned.

Every user gets one row in each, taken from their ``users_integrations`` row when they have one. The encrypted
values are copied as stored, so no secret is decrypted, and ``strava_clients.version`` keeps the old row's version,
so a client's ``If-Match`` read before the upgrade still holds. A Garmin token cleared by an unlink was stored as a
JSON ``null``; it becomes SQL ``NULL``. ``users_integrations`` is then dropped.

Each direction locks the tables it copies from before reading them, so a process of the other release still running
during the upgrade cannot commit a token write after the copy that the drop would then lose: a write in flight
commits first and is copied, and a later one waits and then fails on the dropped table.

The downgrade recreates ``users_integrations`` as the v0.21 baseline declared it, fills one row per user from the
three tables (``version`` from ``strava_clients``), and drops them.

Revision ID: 304dc6e88eb3
Revises: 3f6b2d8a9c41
Create Date: 2026-12-14 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "304dc6e88eb3"
down_revision: str | None = "3f6b2d8a9c41"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ENCRYPTED = "encrypted at rest with Fernet key"


def _user_id_column(comment: str) -> sa.Column:
    """Return the ``user_id`` column of a per-user provider table.

    Args:
        comment: The column comment.

    Returns:
        The column, a foreign key to ``users`` that cascades on delete.
    """
    return sa.Column(
        "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, comment=comment
    )


def upgrade() -> None:
    """Create the three provider tables, copy every user's data into them and drop ``users_integrations``."""
    op.create_table(
        "strava_clients",
        sa.Column("id", sa.Uuid(), nullable=False),
        _user_id_column("User the Strava application belongs to"),
        sa.Column("client_id", sa.String(length=512), nullable=True, comment=f"Strava client ID {_ENCRYPTED}"),
        sa.Column("client_secret", sa.String(length=512), nullable=True, comment=f"Strava client secret {_ENCRYPTED}"),
        sa.Column(
            "version",
            sa.Integer(),
            server_default="1",
            nullable=False,
            comment="Optimistic-concurrency counter, surfaced to clients as the ETag",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_strava_clients_user_id", "strava_clients", ["user_id"], unique=True)
    op.create_table(
        "strava_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        _user_id_column("User the Strava link belongs to"),
        sa.Column(
            "access_token",
            sa.String(length=512),
            nullable=True,
            comment=f"Strava token after link process {_ENCRYPTED}",
        ),
        sa.Column(
            "refresh_token",
            sa.String(length=512),
            nullable=True,
            comment=f"Strava refresh token after link process {_ENCRYPTED}",
        ),
        sa.Column(
            "token_expires_at", sa.DateTime(timezone=True), nullable=True, comment="Strava token expiration date"
        ),
        sa.Column(
            "revoked_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When Strava refused the refresh token; Strava data is deleted after the grace period",
        ),
        sa.Column(
            "sync_gear",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Whether Strava gear is to be synced",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_strava_links_user_id", "strava_links", ["user_id"], unique=True)
    op.create_table(
        "garmin_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        _user_id_column("User the Garmin Connect link belongs to"),
        sa.Column(
            "token",
            sa.JSON(),
            nullable=True,
            comment="Garmin Connect token, its secrets encrypted at rest with Fernet key",
        ),
        sa.Column(
            "sync_gear",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Whether Garmin Connect gear is to be synced",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_garmin_links_user_id", "garmin_links", ["user_id"], unique=True)

    op.execute("LOCK TABLE users_integrations IN ACCESS EXCLUSIVE MODE")
    op.execute(
        "INSERT INTO strava_clients (id, user_id, client_id, client_secret, version) "
        "SELECT gen_random_uuid(), u.id, i.strava_client_id, i.strava_client_secret, COALESCE(i.version, 1) "
        "FROM users u LEFT JOIN users_integrations i ON i.user_id = u.id"
    )
    op.execute(
        "INSERT INTO strava_links "
        "(id, user_id, access_token, refresh_token, token_expires_at, revoked_at, sync_gear) "
        "SELECT gen_random_uuid(), u.id, i.strava_token, i.strava_refresh_token, i.strava_token_expires_at, "
        "i.strava_revoked_at, COALESCE(i.strava_sync_gear, false) "
        "FROM users u LEFT JOIN users_integrations i ON i.user_id = u.id"
    )
    # An unlink stored ``None`` as a JSON ``null``; the new column keeps "not linked" as SQL NULL.
    op.execute(
        "INSERT INTO garmin_links (id, user_id, token, sync_gear) "
        "SELECT gen_random_uuid(), u.id, "
        "CASE WHEN json_typeof(i.garminconnect_token) = 'null' THEN NULL ELSE i.garminconnect_token END, "
        "COALESCE(i.garminconnect_sync_gear, false) "
        "FROM users u LEFT JOIN users_integrations i ON i.user_id = u.id"
    )

    op.drop_index("ix_users_integrations_user_id", table_name="users_integrations")
    op.drop_table("users_integrations")


def downgrade() -> None:
    """Recreate ``users_integrations`` as the baseline declared it, fill it from the provider tables, drop them."""
    op.create_table(
        "users_integrations",
        sa.Column(
            "strava_token",
            sa.String(length=512),
            nullable=True,
            comment=f"Strava token after link process {_ENCRYPTED}",
        ),
        sa.Column(
            "strava_refresh_token",
            sa.String(length=512),
            nullable=True,
            comment=f"Strava refresh token after link process {_ENCRYPTED}",
        ),
        sa.Column(
            "strava_token_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Strava token expiration date",
        ),
        sa.Column("strava_sync_gear", sa.Boolean(), nullable=False, comment="Whether Strava gear is to be synced"),
        sa.Column(
            "garminconnect_sync_gear",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Whether Garmin Connect gear is to be synced",
        ),
        sa.Column("strava_client_id", sa.String(length=512), nullable=True, comment=f"Strava client ID {_ENCRYPTED}"),
        sa.Column(
            "strava_client_secret",
            sa.String(length=512),
            nullable=True,
            comment=f"Strava client secret {_ENCRYPTED}",
        ),
        sa.Column("garminconnect_token", sa.JSON(), nullable=True, comment="Garmin Connect token"),
        sa.Column(
            "version",
            sa.Integer(),
            server_default="1",
            nullable=False,
            comment="Optimistic-concurrency counter, surfaced to clients as the ETag",
        ),
        sa.Column(
            "strava_revoked_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When Strava refused the refresh token; Strava data is deleted after the grace period",
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        _user_id_column("User ID that the integration belongs"),
        sa.PrimaryKeyConstraint("id", name="users_integrations_pkey"),
    )
    op.create_index("ix_users_integrations_user_id", "users_integrations", ["user_id"], unique=True)
    op.execute("LOCK TABLE strava_clients, strava_links, garmin_links IN ACCESS EXCLUSIVE MODE")
    op.execute(
        "INSERT INTO users_integrations (id, user_id, strava_client_id, strava_client_secret, strava_token, "
        "strava_refresh_token, strava_token_expires_at, strava_revoked_at, strava_sync_gear, garminconnect_token, "
        "garminconnect_sync_gear, version) "
        "SELECT gen_random_uuid(), u.id, c.client_id, c.client_secret, l.access_token, l.refresh_token, "
        "l.token_expires_at, l.revoked_at, COALESCE(l.sync_gear, false), g.token, COALESCE(g.sync_gear, false), "
        "COALESCE(c.version, 1) "
        "FROM users u "
        "LEFT JOIN strava_clients c ON c.user_id = u.id "
        "LEFT JOIN strava_links l ON l.user_id = u.id "
        "LEFT JOIN garmin_links g ON g.user_id = u.id"
    )

    op.drop_index("ix_garmin_links_user_id", table_name="garmin_links")
    op.drop_table("garmin_links")
    op.drop_index("ix_strava_links_user_id", table_name="strava_links")
    op.drop_table("strava_links")
    op.drop_index("ix_strava_clients_user_id", table_name="strava_clients")
    op.drop_table("strava_clients")
