"""The import-items revision adds the record of what a bulk import touched; its downgrade drops it."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "4b9d1f6c2e85"
_REVISION = "9a6e3d0b7c41"
_TABLE = "activity_ingestion_job_items"


def test_the_upgrade_adds_the_table_and_the_downgrade_drops_it(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert _TABLE not in sa.inspect(upgrade_db).get_table_names()

    alembic_chain.upgrade(upgrade_db, _REVISION)
    assert _TABLE in sa.inspect(upgrade_db).get_table_names()

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)
    assert _TABLE not in sa.inspect(upgrade_db).get_table_names()
