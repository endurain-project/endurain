"""The activity best efforts revision adds the table and registers its backfill, and its downgrade removes both.

The migration is registered pending when there are samples stored before the table, and executed on a database
without any.
"""

import uuid

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "3e8b5f1c9d47"
_REVISION = "fe77da164f5d"
_BEST_EFFORTS_MIGRATION_ID = 30


def _best_efforts_row(engine) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            sa.text("SELECT name, executed FROM migrations WHERE id = :id"), {"id": _BEST_EFFORTS_MIGRATION_ID}
        )
        found = row.mappings().one_or_none()
    return dict(found) if found is not None else None


def _insert_samples(engine) -> None:
    """Store one activity with samples, as stored before the table existed."""
    user_id = uuid.uuid4()
    activity_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', 'ada', 'ada@example.com', 'us', true, false, true, 'female', 'regular', "
                "'monday', 'metric', 'euro')"
            ),
            {"id": user_id},
        )
        connection.execute(
            sa.text(
                "INSERT INTO activities (id, user_id, distance, activity_type, start_time, end_time, created_at, "
                "visibility, total_elapsed_time, total_timer_time, hide_start_time, hide_location, hide_map, hide_hr, "
                "hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, hide_laps, hide_workout_sets_steps, "
                "hide_gear, hide_calories, is_hidden) VALUES (:id, :user_id, 0, 1, now(), now(), now(), 0, 0, 0, "
                "false, false, false, false, false, false, false, false, false, false, false, false, false, false)"
            ),
            {"id": activity_id, "user_id": user_id},
        )
        connection.execute(
            sa.text("INSERT INTO activity_samples (activity_id, offsets_ms) VALUES (:id, ARRAY[0])"),
            {"id": activity_id},
        )


def test_the_upgrade_registers_the_migration_as_pending_on_a_database_with_samples(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_samples(upgrade_db)
    assert _best_efforts_row(upgrade_db) is None

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _best_efforts_row(upgrade_db) == {"name": "v2027.1.0", "executed": False}


def test_the_upgrade_registers_the_migration_executed_on_a_database_without_samples(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _best_efforts_row(upgrade_db) == {"name": "v2027.1.0", "executed": True}


def test_the_downgrade_deletes_the_migration_row(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _best_efforts_row(upgrade_db) is None


def test_the_upgrade_creates_the_table_and_the_downgrade_drops_it(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    assert sa.inspect(upgrade_db).has_table("activity_best_efforts")

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert not sa.inspect(upgrade_db).has_table("activity_best_efforts")
