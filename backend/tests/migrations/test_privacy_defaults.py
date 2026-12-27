"""The privacy-defaults revision seeds what accounts started with so far and leaves the accounts there are alone."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "4c9a7e2f5b81"
_REVISION = "b27d5e90c6a3"


def _defaults(upgrade_db) -> set[str]:
    columns = sa.inspect(upgrade_db).get_columns("server_settings")
    return {column["name"] for column in columns if column["name"].startswith("default_")}


def test_the_upgrade_has_a_default_for_every_privacy_setting_as_accounts_started_so_far(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    owned = {"id", "user_id", "version", "default_activity_visibility"}
    columns = sa.inspect(upgrade_db).get_columns("users_privacy_settings")
    settings = {column["name"] for column in columns} - owned
    assert _defaults(upgrade_db) == {"default_activity_visibility"} | {f"default_{name}" for name in settings}
    with upgrade_db.connect() as connection:
        row = connection.execute(sa.text("SELECT * FROM server_settings")).mappings().one()
    assert row["default_activity_visibility"] == "private"
    assert [name for name in _defaults(upgrade_db) if row[name] is True] == ["default_discoverable"]


def test_the_downgrade_drops_the_defaults(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _defaults(upgrade_db) == set()
