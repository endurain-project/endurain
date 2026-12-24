"""The folder-scan revision adds a switch that is off for an existing install; its downgrade drops it."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "7e2f4b8d6a13"
_REVISION = "4b9d1f6c2e85"
_COLUMN = "bulk_import_folder_scan_enabled"


def _columns(upgrade_db) -> set[str]:
    return {column["name"] for column in sa.inspect(upgrade_db).get_columns("server_settings")}


def test_the_upgrade_adds_the_switch_off(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert _COLUMN not in _columns(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        assert (
            connection.execute(sa.text("SELECT bulk_import_folder_scan_enabled FROM server_settings")).scalar_one()
            is False
        )


def test_the_downgrade_drops_the_switch(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _COLUMN not in _columns(upgrade_db)
