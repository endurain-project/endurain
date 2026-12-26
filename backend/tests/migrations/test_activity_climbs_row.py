"""The climbs revision registers the data migration that corrects the activities stored as a workout.

The migration is registered pending when a workout or a multisport activity is stored, and executed otherwise.
"""

import uuid

import pytest
import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "9b3e6d14a7c2"
_REVISION = "3e8b5f1c9d47"
_WORKOUT_TYPES_MIGRATION_ID = 29


def _row(engine) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            sa.text("SELECT name, executed FROM migrations WHERE id = :id"), {"id": _WORKOUT_TYPES_MIGRATION_ID}
        )
        found = row.mappings().one_or_none()
    return dict(found) if found is not None else None


def _insert_activity(engine, activity_type: int) -> None:
    """Store one activity, as it was before the climbs revision."""
    user_id = uuid.uuid4()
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
                "hide_gear, hide_calories, is_hidden) VALUES (:id, :user_id, 0, :type, now(), now(), now(), 0, 0, 0, "
                "false, false, false, false, false, false, false, false, false, false, false, false, false, false)"
            ),
            {"id": uuid.uuid4(), "user_id": user_id, "type": activity_type},
        )


@pytest.mark.parametrize(("activity_type", "executed"), [(10, False), (48, False), (1, True), (None, True)], ids=str)
def test_the_upgrade_registers_the_migration_pending_only_where_it_has_work(upgrade_db, activity_type, executed):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    if activity_type is not None:
        _insert_activity(upgrade_db, activity_type)
    assert _row(upgrade_db) is None

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _row(upgrade_db) == {"name": "v2027.1.0", "executed": executed}


def test_the_downgrade_deletes_the_row_and_the_table(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _row(upgrade_db) is None
    assert "activity_climbs" not in sa.inspect(upgrade_db).get_table_names()
