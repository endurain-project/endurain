"""The v2027.1 upgrade gate refuses while a v0.22 data migration is pending, on the real Alembic history."""

import uuid

import pytest
import sqlalchemy as sa

from tests._helpers import alembic_chain

_GATE = "89816b85d583"


def _insert_user(engine) -> None:
    """Add a user, the minimum that makes the gate treat the database as an install in use."""
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', 'ada', 'ada@example.com', 'us', true, false, true, 'female', 'admin', "
                "'monday', 'metric', 'euro')"
            ),
            {"id": uuid.uuid4()},
        )


def _set_data_migrations(engine, executed: dict[int, bool]) -> None:
    """Set the executed state of the v0.22 data migrations, deleting those absent from ``executed``."""
    with engine.begin() as connection:
        for migration_id in alembic_chain.V0_22_DATA_MIGRATIONS:
            if migration_id in executed:
                connection.execute(
                    sa.text("UPDATE migrations SET executed = :executed WHERE id = :id"),
                    {"id": migration_id, "executed": executed[migration_id]},
                )
            else:
                connection.execute(sa.text("DELETE FROM migrations WHERE id = :id"), {"id": migration_id})


def _version(engine) -> str:
    with engine.connect() as connection:
        return connection.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()


def test_a_fresh_install_without_users_passes_with_every_migration_pending(upgrade_db):
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_22_HEAD)
    _set_data_migrations(upgrade_db, dict.fromkeys(alembic_chain.V0_22_DATA_MIGRATIONS, False))

    alembic_chain.upgrade(upgrade_db, _GATE)

    assert _version(upgrade_db) == _GATE


def test_the_upgrade_passes_when_every_v0_22_data_migration_is_executed(upgrade_db):
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_22_HEAD)
    _insert_user(upgrade_db)
    alembic_chain.finish_v0_22_data_migrations(upgrade_db)

    alembic_chain.upgrade(upgrade_db, "head")

    assert _version(upgrade_db) != alembic_chain.V0_22_HEAD


def test_the_upgrade_names_the_pending_and_absent_migrations_in_order_and_changes_nothing(upgrade_db):
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_22_HEAD)
    _insert_user(upgrade_db)
    _set_data_migrations(upgrade_db, {15: True, 16: False, 17: True})

    with pytest.raises(RuntimeError) as error:
        alembic_chain.upgrade(upgrade_db, "head")

    assert str(error.value).startswith("Data migrations 16, 18 ")
    assert "v0.22.x" in str(error.value)
    assert _version(upgrade_db) == alembic_chain.V0_22_HEAD


@pytest.mark.parametrize("pending", alembic_chain.V0_22_DATA_MIGRATIONS)
def test_each_pending_v0_22_data_migration_is_refused(upgrade_db, pending):
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_22_HEAD)
    _insert_user(upgrade_db)
    alembic_chain.finish_v0_22_data_migrations(upgrade_db)
    _set_data_migrations(
        upgrade_db, {migration_id: migration_id != pending for migration_id in alembic_chain.V0_22_DATA_MIGRATIONS}
    )

    with pytest.raises(RuntimeError, match=rf"^Data migrations {pending} "):
        alembic_chain.upgrade(upgrade_db, "head")
