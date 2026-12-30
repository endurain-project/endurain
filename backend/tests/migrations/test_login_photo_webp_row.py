"""The login photo WebP revision registers the data migration that converts the stored login photo.

The migration is registered pending when a login photo is set, and executed when none is; the downgrade deletes the
row.
"""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "ec063b789c97"
_REVISION = "b7d41e9a3c62"
_LOGIN_PHOTO_WEBP_MIGRATION_ID = 21


def _login_photo_webp_row(engine) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            sa.text("SELECT name, executed FROM migrations WHERE id = :id"), {"id": _LOGIN_PHOTO_WEBP_MIGRATION_ID}
        )
        found = row.mappings().one_or_none()
    return dict(found) if found is not None else None


def _set_login_photo(engine) -> None:
    with engine.begin() as connection:
        connection.execute(sa.text("UPDATE server_settings SET login_photo_set = true"))


def test_the_upgrade_registers_the_migration_as_pending_when_a_login_photo_is_set(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _set_login_photo(upgrade_db)
    assert _login_photo_webp_row(upgrade_db) is None

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _login_photo_webp_row(upgrade_db) == {"name": "v2027.1.0", "executed": False}


def test_the_upgrade_registers_the_migration_executed_when_no_login_photo_is_set(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _login_photo_webp_row(upgrade_db) == {"name": "v2027.1.0", "executed": True}


def test_the_downgrade_deletes_the_migration_row(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _login_photo_webp_row(upgrade_db) is None
