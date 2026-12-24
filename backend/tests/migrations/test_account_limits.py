"""The account-limits revision adds server defaults that limit nothing and overrides that are unset."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "a4f2c8d17e36"
_REVISION = "c7e1b95d2f48"
_LIMITS = {"activity_detail_days", "media_quota_bytes", "bulk_import_allowed"}


def _limit_columns(upgrade_db, table: str) -> set[str]:
    return _LIMITS & {column["name"] for column in sa.inspect(upgrade_db).get_columns(table)}


def test_the_upgrade_adds_defaults_that_limit_nothing(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert (_limit_columns(upgrade_db, "server_settings"), _limit_columns(upgrade_db, "users")) == (set(), set())

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _limit_columns(upgrade_db, "users") == _LIMITS
    with upgrade_db.connect() as connection:
        defaults = connection.execute(
            sa.text("SELECT activity_detail_days, media_quota_bytes, bulk_import_allowed FROM server_settings")
        ).one()
    assert tuple(defaults) == (0, 0, True)


def test_the_downgrade_drops_what_the_upgrade_added(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert (_limit_columns(upgrade_db, "server_settings"), _limit_columns(upgrade_db, "users")) == (set(), set())
