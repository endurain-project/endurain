"""The file-counts revision adds nullable skipped-count and failed-names columns; its downgrade drops them."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "d4a9e2c7f135"
_REVISION = "5c8e1f3a7b94"


def _columns(upgrade_db) -> dict[str, dict]:
    return {column["name"]: column for column in sa.inspect(upgrade_db).get_columns("activity_ingestion_jobs")}


def test_the_upgrade_adds_a_nullable_count_and_a_nullable_json_list(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert not {"files_skipped", "rows_unmatched", "failed_files"} & set(_columns(upgrade_db))

    alembic_chain.upgrade(upgrade_db, _REVISION)

    columns = _columns(upgrade_db)
    assert isinstance(columns["files_skipped"]["type"], sa.Integer)
    assert columns["files_skipped"]["nullable"] is True
    assert isinstance(columns["rows_unmatched"]["type"], sa.Integer)
    assert columns["rows_unmatched"]["nullable"] is True
    assert isinstance(columns["failed_files"]["type"], sa.JSON)
    assert columns["failed_files"]["nullable"] is True
    assert alembic_chain.schema_differences(upgrade_db) == []


def test_the_downgrade_drops_both_columns(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert not {"files_skipped", "rows_unmatched", "failed_files"} & set(_columns(upgrade_db))
