"""The gear-counts revision adds four nullable counts to ingestion jobs; its downgrade drops them."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "5c8e1f3a7b94"
_REVISION = "8b3d6f0a2c51"
_COLUMNS = {"gear_created", "gear_skipped", "components_created", "components_skipped"}


def _columns(upgrade_db) -> dict[str, dict]:
    return {column["name"]: column for column in sa.inspect(upgrade_db).get_columns("activity_ingestion_jobs")}


def test_the_upgrade_adds_four_nullable_counts(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert not _COLUMNS & set(_columns(upgrade_db))

    alembic_chain.upgrade(upgrade_db, _REVISION)

    columns = _columns(upgrade_db)
    for name in _COLUMNS:
        assert isinstance(columns[name]["type"], sa.Integer)
        assert columns[name]["nullable"] is True
    assert alembic_chain.schema_differences(upgrade_db) == []


def test_the_downgrade_drops_the_counts(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert not _COLUMNS & set(_columns(upgrade_db))
