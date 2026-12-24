"""The audit-retention revision gives the settings row 90 days and no legal hold; its downgrade drops both."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "2f9b7e4c6d18"
_REVISION = "6d1e9a4c7f25"
_COLUMNS = {"audit_retention_days", "audit_legal_hold"}


def _columns(upgrade_db) -> set[str]:
    return {column["name"] for column in sa.inspect(upgrade_db).get_columns("server_settings")}


def test_the_upgrade_keeps_the_retention_an_install_already_had(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert not _COLUMNS & _columns(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        row = connection.execute(sa.text("SELECT audit_retention_days, audit_legal_hold, version FROM server_settings"))
        assert row.one() == (90, False, 1)


def test_the_downgrade_drops_the_settings(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert not _COLUMNS & _columns(upgrade_db)
