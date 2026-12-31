"""The race marker revision adds whether an activity was a race, not said for the stored activities."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "c7a15e2b9d40"
_REVISION = "d92f4c6a81b7"
_COLUMN = "is_race"


def _columns(engine) -> dict:
    return {column["name"]: column for column in sa.inspect(engine).get_columns("activities")}


def test_the_upgrade_adds_the_marker_unset_for_the_stored_rows(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    column = _columns(upgrade_db)[_COLUMN]
    assert isinstance(column["type"], sa.Boolean)
    assert (column["nullable"], column["default"]) == (True, None)


def test_the_downgrade_drops_the_marker(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _COLUMN not in _columns(upgrade_db)
