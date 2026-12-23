"""The overnight HRV revision adds one nullable column to the nights; its downgrade drops it."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "c4e7a1d95f38"
_REVISION = "2b6f8d3c9e51"


def _columns(upgrade_db) -> dict[str, dict]:
    return {column["name"]: column for column in sa.inspect(upgrade_db).get_columns("health_sleep")}


def test_the_upgrade_adds_a_nullable_reading_with_one_decimal(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert "overnight_hrv_ms" not in _columns(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    column = _columns(upgrade_db)["overnight_hrv_ms"]
    assert (column["type"].precision, column["type"].scale, column["nullable"]) == (5, 1, True)


def test_the_downgrade_drops_the_reading(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert "overnight_hrv_ms" not in _columns(upgrade_db)
