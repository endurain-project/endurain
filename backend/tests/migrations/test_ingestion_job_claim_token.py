"""The ingestion-job claim-token revision adds a nullable uuid column without a default, and its downgrade drops it."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "9afd65316723"
_REVISION = "c04c1a80a2ee"


def _columns(upgrade_db) -> dict[str, dict]:
    return {column["name"]: column for column in sa.inspect(upgrade_db).get_columns("activity_ingestion_jobs")}


def test_the_upgrade_adds_a_nullable_commented_uuid_column_without_a_default(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert "claim_token" not in _columns(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    column = _columns(upgrade_db)["claim_token"]
    assert column["nullable"] is True
    assert isinstance(column["type"], sa.Uuid)
    # No default, so adding the column does not rewrite the table.
    assert column["default"] is None
    assert column["comment"]


def test_the_downgrade_drops_the_column(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert "claim_token" not in _columns(upgrade_db)
