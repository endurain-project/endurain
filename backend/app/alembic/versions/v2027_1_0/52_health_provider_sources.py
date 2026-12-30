"""Name the provider or the app a health data source belongs to

``health_data_sources`` names a provider in a column instead of in its kind: a ``garmin`` source becomes kind
``provider`` with ``provider`` ``garmin``, so another provider needs no migration. The ``source`` of the records keeps
its value, which is the provider's name. A changed source gets its ``updated_at`` stamped, so ``/sync`` sends it again.
No ``version`` moves: nothing a client can edit changes.

A ``client`` source gains ``app_id``, the app that writes with it, and ``origin_app`` and ``origin_name``, the app the
data was read from. A source belongs to an app or to an API key, and there is one per origin of either.

Garmin Connect has one name, ``garmin``: the notifications and the activity ingestion jobs that call it
``garminconnect`` are renamed, so a sync queued before the upgrade still finds its provider.

The downgrade keeps every record. A source of a provider other than Garmin Connect becomes a client source with the
provider's name, one of an app keeps its name and loses its app, and an API key with several sources keeps the oldest.

Revision ID: c84e1f7a3b96
Revises: a3f81c6e4d27
Create Date: 2026-12-28 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c84e1f7a3b96"
down_revision: str | None = "a3f81c6e4d27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "health_data_sources"
_RECORD_TABLES = ("health_steps", "health_weight", "health_water", "health_sleep")
_NEW_CHECKS = {
    "ck_health_data_sources_kind": "kind IN ('manual', 'provider', 'client')",
    "ck_health_data_sources_provider": "(kind = 'provider') = (provider IS NOT NULL)",
    "ck_health_data_sources_provider_name": (
        "provider ~ '^[a-z][a-z0-9_]{0,31}$' AND provider NOT IN ('manual', 'client')"
    ),
    "ck_health_data_sources_app_client": (
        "kind = 'client' OR (app_id IS NULL AND origin_app IS NULL AND origin_name IS NULL)"
    ),
    "ck_health_data_sources_app_or_key": "app_id IS NULL OR api_key_id IS NULL",
}


def _rename_provider(old: str, new: str) -> None:
    """Rename a provider in the stored notifications and activity ingestion jobs."""
    # Type 24 is ``provider_sync_finished``, the one notification that names a synced provider.
    op.execute(
        sa.text(
            "UPDATE notifications SET options = jsonb_set(options::jsonb, '{provider}', to_jsonb(CAST(:new AS text)))"
            "::json WHERE type = 24 AND options ->> 'provider' = :old"
        ).bindparams(old=old, new=new)
    )
    op.execute(
        sa.text("UPDATE activity_ingestion_jobs SET provider = :new WHERE provider = :old").bindparams(old=old, new=new)
    )


def upgrade() -> None:
    """Move the provider out of the kind, and add the app and the origin of a client source."""
    op.add_column(
        _TABLE,
        sa.Column(
            "provider",
            sa.String(length=32),
            nullable=True,
            comment="Name of the provider whose sync writes with the source, such as garmin; NULL for the other kinds",
        ),
    )
    op.add_column(
        _TABLE,
        sa.Column(
            "app_id",
            sa.String(length=255),
            nullable=True,
            comment="Reverse-domain name of the app a client source belongs to, as the app claims it",
        ),
    )
    op.add_column(
        _TABLE,
        sa.Column(
            "origin_app",
            sa.String(length=255),
            nullable=True,
            comment="Package name or bundle id of the app the data was read from, as the sender claims it",
        ),
    )
    op.add_column(
        _TABLE,
        sa.Column("origin_name", sa.String(length=100), nullable=True, comment="Readable name of the origin app"),
    )
    op.drop_constraint("ck_health_data_sources_kind", _TABLE, type_="check")
    op.drop_index("uq_health_data_sources_user_kind", table_name=_TABLE)
    op.drop_constraint("uq_health_data_sources_api_key_id", _TABLE, type_="unique")
    op.execute(
        "UPDATE health_data_sources SET kind = 'provider', provider = 'garmin', updated_at = now() "
        "WHERE kind = 'garmin'"
    )
    op.alter_column(
        _TABLE,
        "kind",
        existing_type=sa.String(length=32),
        existing_nullable=False,
        comment="Who writes: manual (the app itself), provider (a provider's sync) or client (an app or an API key)",
        existing_comment="Who writes: manual (the app), garmin (the Garmin Connect sync) or client (an API key)",
    )
    for name, condition in _NEW_CHECKS.items():
        op.create_check_constraint(name, _TABLE, condition)
    op.create_index(
        "uq_health_data_sources_user_manual",
        _TABLE,
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'manual'"),
    )
    op.create_index(
        "uq_health_data_sources_user_provider",
        _TABLE,
        ["user_id", "provider"],
        unique=True,
        postgresql_where=sa.text("kind = 'provider'"),
    )
    op.create_index(
        "uq_health_data_sources_user_app_origin",
        _TABLE,
        ["user_id", "app_id", "origin_app"],
        unique=True,
        postgresql_where=sa.text("app_id IS NOT NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "uq_health_data_sources_api_key_origin",
        _TABLE,
        ["api_key_id", "origin_app"],
        unique=True,
        postgresql_where=sa.text("api_key_id IS NOT NULL"),
        postgresql_nulls_not_distinct=True,
    )
    _rename_provider("garminconnect", "garmin")


def downgrade() -> None:
    """Put the provider back into the kind; what the kinds cannot name becomes a client source."""
    _rename_provider("garmin", "garminconnect")
    for name in (
        "uq_health_data_sources_api_key_origin",
        "uq_health_data_sources_user_app_origin",
        "uq_health_data_sources_user_provider",
        "uq_health_data_sources_user_manual",
    ):
        op.drop_index(name, table_name=_TABLE)
    for name in _NEW_CHECKS:
        op.drop_constraint(name, _TABLE, type_="check")
    sources = sa.table(_TABLE, sa.column("id"), sa.column("provider"))
    for table in _RECORD_TABLES:
        records = sa.table(table, sa.column("source"), sa.column("data_source_id"))
        op.execute(
            sa.update(records)
            .where(records.c.data_source_id == sources.c.id, sources.c.provider != "garmin")
            .values(source="client")
        )
    op.execute(
        "UPDATE health_data_sources SET kind = CASE WHEN provider = 'garmin' THEN 'garmin' ELSE 'client' END, "
        "name = CASE WHEN provider = 'garmin' THEN NULL ELSE provider END, updated_at = now() "
        "WHERE kind = 'provider'"
    )
    op.execute(
        "UPDATE health_data_sources AS sources SET api_key_id = NULL FROM ("
        "SELECT id, row_number() OVER (PARTITION BY api_key_id ORDER BY created_at, id) AS position "
        "FROM health_data_sources WHERE api_key_id IS NOT NULL"
        ") AS ranked WHERE ranked.id = sources.id AND ranked.position > 1"
    )
    for column in ("origin_name", "origin_app", "app_id", "provider"):
        op.drop_column(_TABLE, column)
    op.alter_column(
        _TABLE,
        "kind",
        existing_type=sa.String(length=32),
        existing_nullable=False,
        comment="Who writes: manual (the app), garmin (the Garmin Connect sync) or client (an API key)",
        existing_comment=(
            "Who writes: manual (the app itself), provider (a provider's sync) or client (an app or an API key)"
        ),
    )
    op.create_check_constraint("ck_health_data_sources_kind", _TABLE, "kind IN ('manual', 'garmin', 'client')")
    op.create_unique_constraint("uq_health_data_sources_api_key_id", _TABLE, ["api_key_id"])
    op.create_index(
        "uq_health_data_sources_user_kind",
        _TABLE,
        ["user_id", "kind"],
        unique=True,
        postgresql_where=sa.text("kind IN ('manual', 'garmin')"),
    )
