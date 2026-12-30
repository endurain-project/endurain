"""The threshold-use revision adds the switch that leaves an activity out of the detected thresholds, off."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "9e4c1a7f3d52"
_REVISION = "c7a15e2b9d40"
_COLUMN = "excluded_from_thresholds"


def _columns(engine) -> dict:
    return {column["name"]: column for column in sa.inspect(engine).get_columns("activities")}


def test_the_upgrade_adds_the_switch_off_for_the_stored_rows(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    column = _columns(upgrade_db)[_COLUMN]
    assert (column["nullable"], column["default"]) == (False, "false")


def test_the_downgrade_drops_the_switch(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _COLUMN not in _columns(upgrade_db)
