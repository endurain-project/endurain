"""The activity file compression revision registers the data migration that compresses the files stored before it.

The migration is registered pending when an activity exists, and executed on a database without any. The downgrade
deletes the row and drops the replaced blobs table.
"""

import uuid

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "a3e7c1d94b28"
_REVISION = "4b9e2c7a1d35"
_COMPRESSION_MIGRATION_ID = 24
_TABLE = "activity_file_replaced_blobs"


def _has_table(engine) -> bool:
    return sa.inspect(engine).has_table(_TABLE)


def _compression_row(engine) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            sa.text("SELECT name, executed FROM migrations WHERE id = :id"), {"id": _COMPRESSION_MIGRATION_ID}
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
                "hide_gear, hide_calories, is_hidden) VALUES (:id, :user_id, 0, 1, now(), now(), now(), 0, 0, 0, "
                "false, false, false, false, false, false, false, false, false, false, false, false, false, false)"
            ),
            {"id": uuid.uuid4(), "user_id": user_id},
        )


def test_the_upgrade_registers_the_migration_as_pending_on_a_database_with_an_activity(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_activity(upgrade_db)
    assert _compression_row(upgrade_db) is None

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _compression_row(upgrade_db) == {"name": "v2027.1.0", "executed": False}


def test_the_upgrade_registers_the_migration_executed_on_a_database_without_activities(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _compression_row(upgrade_db) == {"name": "v2027.1.0", "executed": True}


def test_the_downgrade_deletes_the_migration_row(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _compression_row(upgrade_db) is None


def test_the_upgrade_creates_the_replaced_blobs_table(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert not _has_table(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _has_table(upgrade_db)
    assert [column["name"] for column in sa.inspect(upgrade_db).get_columns(_TABLE)] == [
        "id",
        "storage_key",
        "replaced_at",
    ]


def test_the_downgrade_drops_the_replaced_blobs_table(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert not _has_table(upgrade_db)
