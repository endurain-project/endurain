"""The merge revision registers the merge data migration, and its downgrade deletes the row.

The merge is registered pending when there are activities to merge, and executed on a database without any.
"""

import uuid

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "e6b3f9a1c4d7"
_REVISION = "c3d8f1a6b2e9"
_MERGE_MIGRATION_ID = 16


def _merge_row(engine) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            sa.text("SELECT name, executed FROM migrations WHERE id = :id"), {"id": _MERGE_MIGRATION_ID}
        )
        found = row.mappings().one_or_none()
    return dict(found) if found is not None else None


def _insert_activity(engine) -> None:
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
                "hide_gear, is_hidden) VALUES (gen_random_uuid(), :user_id, 0, 1, now(), now(), now(), 0, 0, 0, "
                "false, false, false, false, false, false, false, false, false, false, false, false, false)"
            ),
            {"user_id": user_id},
        )


def test_the_upgrade_registers_the_merge_as_pending(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_activity(upgrade_db)
    assert _merge_row(upgrade_db) is None

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _merge_row(upgrade_db) == {"name": "v0.22.0", "executed": False}


def test_the_upgrade_registers_the_merge_executed_on_a_database_without_activities(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _merge_row(upgrade_db) == {"name": "v0.22.0", "executed": True}


def test_the_downgrade_deletes_the_merge_row(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _merge_row(upgrade_db) is None
