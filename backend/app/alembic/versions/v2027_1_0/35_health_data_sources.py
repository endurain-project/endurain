"""Keep a day's steps from each source and let the user order the sources

Adds ``health_data_sources``, the places a user's health data comes from (the app itself, Garmin Connect, one per API
key), and ``health_source_priorities``, the order the user puts them in per metric. Every existing user gets a
``manual`` source and an empty priority per metric, which keeps the default order; a user with a record Garmin Connect
wrote gets a ``garmin`` source.

``health_steps`` gains ``data_source_id`` and holds one row per user, date and source instead of one per user and date.
An existing row belongs to the source its ``source`` names; one that names neither ``manual`` nor ``garmin`` becomes
manual. Every row gets its ``updated_at`` stamped, so ``/sync`` sends it again with its source. No ``version`` moves:
nothing a client can edit changes.

The downgrade keeps one row per user and date, of the first source in the default order (manual, then Garmin Connect,
then the API keys' in the order they were created), and **loses the others**. It drops both tables.

Revision ID: 5d2f8b6a1c74
Revises: 1e8c5a7f3d92
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "5d2f8b6a1c74"
down_revision: str | None = "1e8c5a7f3d92"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _create_data_sources() -> None:
    """Create the data sources table."""
    op.create_table(
        "health_data_sources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False, comment="User ID that the data source belongs to"),
        sa.Column(
            "kind",
            sa.String(length=32),
            nullable=False,
            comment="Who writes: manual (the app), garmin (the Garmin Connect sync) or client (an API key)",
        ),
        sa.Column(
            "name",
            sa.String(length=100),
            nullable=True,
            comment="The user's label for a client source; NULL without one",
        ),
        sa.Column(
            "api_key_id", sa.Uuid(), nullable=True, comment="API key a client source writes with; NULL when it has none"
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="When the data source was created",
        ),
        sa.Column(
            "version",
            sa.Integer(),
            server_default="1",
            nullable=False,
            comment="Optimistic-concurrency counter, surfaced to clients as the ETag",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="When the record last changed",
        ),
        sa.CheckConstraint("kind IN ('manual', 'garmin', 'client')", name="ck_health_data_sources_kind"),
        sa.CheckConstraint("api_key_id IS NULL OR kind = 'client'", name="ck_health_data_sources_api_key_client"),
        sa.CheckConstraint("name IS NULL OR kind = 'client'", name="ck_health_data_sources_name_client"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["api_key_id"], ["users_api_keys.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("api_key_id", name="uq_health_data_sources_api_key_id"),
    )
    op.create_index("ix_health_data_sources_user_id", "health_data_sources", ["user_id"])
    op.create_index("ix_health_data_sources_user_updated_at_id", "health_data_sources", ["user_id", "updated_at", "id"])
    op.create_index(
        "uq_health_data_sources_user_kind",
        "health_data_sources",
        ["user_id", "kind"],
        unique=True,
        postgresql_where=sa.text("kind IN ('manual', 'garmin')"),
    )


def _create_source_priorities() -> None:
    """Create the source priorities table."""
    op.create_table(
        "health_source_priorities",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False, comment="User ID that the priority belongs to"),
        sa.Column("metric", sa.String(length=32), nullable=False, comment="Health metric the sources are ordered for"),
        sa.Column(
            "data_source_ids",
            postgresql.ARRAY(sa.Uuid()),
            server_default="{}",
            nullable=False,
            comment="The user's order of data sources, first wins; empty for the default order",
        ),
        sa.Column(
            "version",
            sa.Integer(),
            server_default="1",
            nullable=False,
            comment="Optimistic-concurrency counter, surfaced to clients as the ETag",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="When the record last changed",
        ),
        sa.CheckConstraint(
            "metric IN ('steps', 'weight', 'water', 'sleep')", name="ck_health_source_priorities_metric"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "metric", name="uq_health_source_priorities_user_metric"),
    )
    op.create_index(
        "ix_health_source_priorities_user_updated_at_id", "health_source_priorities", ["user_id", "updated_at", "id"]
    )


def upgrade() -> None:
    """Create the sources and their priorities, and give every steps row its source."""
    _create_data_sources()
    _create_source_priorities()
    op.execute("INSERT INTO health_data_sources (id, user_id, kind) SELECT gen_random_uuid(), id, 'manual' FROM users")
    op.execute(
        "INSERT INTO health_data_sources (id, user_id, kind) SELECT gen_random_uuid(), user_id, 'garmin' FROM ("
        "SELECT user_id FROM health_steps WHERE source = 'garmin' "
        "UNION SELECT user_id FROM health_weight WHERE source = 'garmin' "
        "UNION SELECT user_id FROM health_sleep WHERE source = 'garmin' OR garminconnect_sleep_id IS NOT NULL"
        ") AS garmin_users"
    )
    op.execute(
        "INSERT INTO health_source_priorities (id, user_id, metric) SELECT gen_random_uuid(), users.id, metrics.metric "
        "FROM users CROSS JOIN (VALUES ('steps'), ('weight'), ('water'), ('sleep')) AS metrics (metric)"
    )

    op.add_column(
        "health_steps",
        sa.Column("data_source_id", sa.Uuid(), nullable=True, comment="Data source that wrote the steps"),
    )
    op.execute(
        "UPDATE health_steps AS steps SET data_source_id = sources.id, source = sources.kind, updated_at = now() "
        "FROM health_data_sources AS sources WHERE sources.user_id = steps.user_id "
        "AND sources.kind = CASE WHEN steps.source = 'garmin' THEN 'garmin' ELSE 'manual' END"
    )
    op.alter_column("health_steps", "data_source_id", nullable=False)
    op.create_foreign_key(
        "health_steps_data_source_id_fkey",
        "health_steps",
        "health_data_sources",
        ["data_source_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_health_steps_data_source_id", "health_steps", ["data_source_id"])
    op.drop_constraint("uq_health_steps_user_date", "health_steps", type_="unique")
    op.create_unique_constraint(
        "uq_health_steps_user_date_source", "health_steps", ["user_id", "date", "data_source_id"]
    )


def downgrade() -> None:
    """Keep the first source's row of each day, and drop the sources and their priorities."""
    op.execute(
        "DELETE FROM health_steps USING ("
        "SELECT steps.id, row_number() OVER ("
        "PARTITION BY steps.user_id, steps.date "
        "ORDER BY array_position(ARRAY['manual', 'garmin', 'client'], sources.kind::text), "
        "sources.created_at, sources.id) AS position "
        "FROM health_steps AS steps JOIN health_data_sources AS sources ON sources.id = steps.data_source_id"
        ") AS ranked WHERE ranked.id = health_steps.id AND ranked.position > 1"
    )
    op.drop_constraint("uq_health_steps_user_date_source", "health_steps", type_="unique")
    op.create_unique_constraint("uq_health_steps_user_date", "health_steps", ["user_id", "date"])
    op.drop_index("ix_health_steps_data_source_id", table_name="health_steps")
    op.drop_constraint("health_steps_data_source_id_fkey", "health_steps", type_="foreignkey")
    op.drop_column("health_steps", "data_source_id")
    op.drop_table("health_source_priorities")
    op.drop_table("health_data_sources")
