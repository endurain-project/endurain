"""The heart-rate source revision leaves the source of every existing activity unknown, and its downgrade drops it.

It registers the data migration that reads the sources from the retained files: pending when an activity references
one, executed otherwise. The downgrade deletes that row.
"""

import uuid

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "d7a2f9c4b813"
_REVISION = "e6b3d9f1a572"
_HEART_RATE_SOURCES_MIGRATION_ID = 26


def _insert_activity(engine) -> uuid.UUID:
    """Store one user and one activity of theirs with an average heart rate, and return the activity's id."""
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
                "hide_gear, hide_calories, is_hidden, average_hr) VALUES (:id, :user_id, 0, 1, now(), now(), "
                "now(), 0, 0, 0, false, false, false, false, false, false, false, false, false, false, false, false, "
                "false, false, 150)"
            ),
            {"id": activity_id, "user_id": user_id},
        )
    return activity_id


def _retain_a_file(engine, activity_id: uuid.UUID) -> None:
    """Store a retained file row of the activity's owner and make the activity reference it."""
    file_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activity_files (id, user_id, sha256, storage_key, extension, size_bytes, state) "
                "SELECT :file_id, user_id, :sha256, 'files/run.fit', '.fit', 1, 'attached' FROM activities "
                "WHERE id = :activity_id"
            ),
            {"file_id": file_id, "sha256": "a" * 64, "activity_id": activity_id},
        )
        connection.execute(
            sa.text("UPDATE activities SET file_id = :file_id WHERE id = :activity_id"),
            {"file_id": file_id, "activity_id": activity_id},
        )


def _data_migration_row(engine) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            sa.text("SELECT name, executed FROM migrations WHERE id = :id"), {"id": _HEART_RATE_SOURCES_MIGRATION_ID}
        )
        found = row.mappings().one_or_none()
    return dict(found) if found is not None else None


def _activity_columns(engine) -> dict:
    return {column["name"]: column for column in sa.inspect(engine).get_columns("activities")}


def test_the_upgrade_leaves_the_source_of_an_existing_activity_unknown(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    activity_id = _insert_activity(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        rows = connection.execute(sa.text("SELECT id, average_hr, heart_rate_source FROM activities")).all()
    assert [tuple(row) for row in rows] == [(activity_id, 150, None)]
    column = _activity_columns(upgrade_db)["heart_rate_source"]
    assert column["nullable"] is True
    assert column["comment"]


def test_the_downgrade_drops_the_column_and_keeps_the_activity(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    activity_id = _insert_activity(upgrade_db)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert "heart_rate_source" not in _activity_columns(upgrade_db)
    with upgrade_db.connect() as connection:
        assert connection.execute(sa.text("SELECT id FROM activities")).scalars().all() == [activity_id]


def test_the_upgrade_registers_the_data_migration_as_pending_when_an_activity_references_a_retained_file(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _retain_a_file(upgrade_db, _insert_activity(upgrade_db))
    assert _data_migration_row(upgrade_db) is None

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _data_migration_row(upgrade_db) == {"name": "v2027.1.0", "executed": False}


def test_the_upgrade_registers_the_data_migration_executed_when_no_activity_references_a_retained_file(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_activity(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _data_migration_row(upgrade_db) == {"name": "v2027.1.0", "executed": True}


def test_the_downgrade_deletes_the_data_migration_row(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _data_migration_row(upgrade_db) is None
