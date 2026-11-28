"""The retention revision keeps every existing install keeping its files forever and adds the expiry index."""

import pytest
import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "2b7e5f0c9d31"
_REVISION = "4c9e1a7d3b68"


def _settings(engine) -> dict:
    with engine.connect() as connection:
        return dict(connection.execute(sa.text("SELECT * FROM server_settings")).mappings().one())


def test_an_existing_install_keeps_its_original_files_forever(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    stored = _settings(upgrade_db)
    assert stored["activity_file_retention"] == "forever"
    assert stored["activity_file_retention_days"] == 365


def test_the_upgrade_adds_the_commented_columns_and_the_index_of_the_attached_rows(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    inspector = sa.inspect(upgrade_db)
    columns = {column["name"]: column for column in inspector.get_columns("server_settings")}
    assert columns["activity_file_retention"]["comment"]
    assert columns["activity_file_retention_days"]["comment"]
    indexes = {index["name"]: index for index in inspector.get_indexes("activity_files")}
    assert indexes["ix_activity_files_attached_created_at"]["column_names"] == ["created_at", "id"]


@pytest.mark.parametrize(
    ("column", "value"),
    [("activity_file_retention", "week"), ("activity_file_retention_days", 0), ("activity_file_retention_days", 3651)],
)
def test_the_database_refuses_a_value_out_of_range(upgrade_db, column, value):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    with pytest.raises(sa.exc.IntegrityError), upgrade_db.begin() as connection:
        connection.execute(sa.update(sa.table("server_settings", sa.column(column))).values({column: value}))


def test_the_downgrade_drops_the_columns_and_the_index(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    inspector = sa.inspect(upgrade_db)
    assert "activity_file_retention" not in {column["name"] for column in inspector.get_columns("server_settings")}
    assert "ix_activity_files_attached_created_at" not in {
        index["name"] for index in inspector.get_indexes("activity_files")
    }
