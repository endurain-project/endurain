"""The files-left-out revision adds one nullable count to ingestion jobs; its downgrade drops it."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "3c7a5e9d1b48"
_REVISION = "7e2f4b8d6a13"


def _columns(upgrade_db) -> dict[str, dict]:
    return {column["name"]: column for column in sa.inspect(upgrade_db).get_columns("activity_ingestion_jobs")}


def test_the_upgrade_adds_a_nullable_count(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert "files_left_out" not in _columns(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    column = _columns(upgrade_db)["files_left_out"]
    assert isinstance(column["type"], sa.Integer)
    assert column["nullable"] is True


def test_the_downgrade_drops_the_count(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert "files_left_out" not in _columns(upgrade_db)
