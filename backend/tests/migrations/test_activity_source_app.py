"""The source-app revision adds its four columns to the sources and the ingestion jobs; the downgrade drops them."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "d41c7a9e5f20"
_REVISION = "6e8b30f2c9d7"
_COLUMNS = {"app_id", "app_name", "origin_app", "origin_name"}


def _added(engine, table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(engine).get_columns(table) if column["nullable"]} & _COLUMNS


def test_the_upgrade_adds_the_columns_and_the_downgrade_drops_them(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _added(upgrade_db, "activity_sources") == _COLUMNS
    assert _added(upgrade_db, "activity_ingestion_jobs") == _COLUMNS

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _added(upgrade_db, "activity_sources") == set()
    assert _added(upgrade_db, "activity_ingestion_jobs") == set()
