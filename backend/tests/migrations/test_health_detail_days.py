"""The health-detail revision adds a server default that limits nothing and an override that is unset."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "5d1f8a3c6e90"
_REVISION = "9b3e6d14a7c2"


def _tables_with_the_limit(upgrade_db) -> set[str]:
    inspector = sa.inspect(upgrade_db)
    return {
        table
        for table in ("server_settings", "users")
        if "health_detail_days" in {column["name"] for column in inspector.get_columns(table)}
    }


def test_the_upgrade_adds_a_default_that_limits_nothing(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert _tables_with_the_limit(upgrade_db) == set()

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _tables_with_the_limit(upgrade_db) == {"server_settings", "users"}
    with upgrade_db.connect() as connection:
        assert connection.execute(sa.text("SELECT health_detail_days FROM server_settings")).scalar_one() == 0


def test_the_downgrade_drops_what_the_upgrade_added(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _tables_with_the_limit(upgrade_db) == set()
