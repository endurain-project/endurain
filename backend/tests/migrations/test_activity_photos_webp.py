"""The WebP-photos revision adds a switch that is off for an existing install; its downgrade drops what it adds."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "b6d2f9a4e318"
_REVISION = "a4f2c8d17e36"
_TABLE = "activity_media_replaced_blobs"


def _has(upgrade_db) -> tuple[bool, bool, bool]:
    """Return whether the switch, the mark and the replaced blobs table are there."""
    inspector = sa.inspect(upgrade_db)
    return (
        "activity_photos_webp_enabled" in {column["name"] for column in inspector.get_columns("server_settings")},
        "webp_unsupported" in {column["name"] for column in inspector.get_columns("activity_media")},
        inspector.has_table(_TABLE),
    )


def test_the_upgrade_adds_the_switch_off(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert _has(upgrade_db) == (False, False, False)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _has(upgrade_db) == (True, True, True)
    with upgrade_db.connect() as connection:
        switch = connection.execute(sa.text("SELECT activity_photos_webp_enabled FROM server_settings")).scalar_one()
    assert switch is False


def test_the_downgrade_drops_what_the_upgrade_added(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _has(upgrade_db) == (False, False, False)
