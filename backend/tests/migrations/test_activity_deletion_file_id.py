"""The deletion-file revision adds the nullable file column and the partial index the file reconciliation reads."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "4c9e1a7d3b68"
_REVISION = "7e2b4d9a1c56"


def test_the_upgrade_adds_the_commented_nullable_column_without_a_foreign_key_and_the_partial_index(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    inspector = sa.inspect(upgrade_db)
    columns = {column["name"]: column for column in inspector.get_columns("activity_deletions")}
    assert columns["file_id"]["nullable"] is True
    assert columns["file_id"]["comment"]
    assert not [fk for fk in inspector.get_foreign_keys("activity_deletions") if "file_id" in fk["constrained_columns"]]
    indexes = {index["name"]: index for index in inspector.get_indexes("activity_deletions")}
    index = indexes["ix_activity_deletions_with_file_deleted_at_id"]
    assert index["column_names"] == ["deleted_at", "id"]
    assert "file_id IS NOT NULL" in index["dialect_options"]["postgresql_where"]


def test_the_downgrade_drops_the_column_and_the_index(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    inspector = sa.inspect(upgrade_db)
    assert "file_id" not in {column["name"] for column in inspector.get_columns("activity_deletions")}
    assert "ix_activity_deletions_with_file_deleted_at_id" not in {
        index["name"] for index in inspector.get_indexes("activity_deletions")
    }
