"""The geocoding revision adds the path and the key header, unset for an existing install; its downgrade drops them."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "e8a5c2f71d64"
_REVISION = "b6d2f9a4e318"
_COLUMNS = {"geocoding_path", "geocoding_api_key_header"}


def _columns(upgrade_db) -> set[str]:
    return {column["name"] for column in sa.inspect(upgrade_db).get_columns("server_settings")}


def test_the_upgrade_adds_the_path_and_the_header_unset_and_keeps_the_key(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert not _COLUMNS & _columns(upgrade_db)
    with upgrade_db.begin() as connection:
        connection.execute(sa.text("UPDATE server_settings SET geocoding_api_key = 'token'"))

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        row = connection.execute(
            sa.text("SELECT geocoding_path, geocoding_api_key_header, geocoding_api_key FROM server_settings")
        ).one()
    assert tuple(row) == (None, None, "token")


def test_the_downgrade_drops_the_path_and_the_header(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert not _COLUMNS & _columns(upgrade_db)
