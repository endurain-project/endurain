"""The detected training thresholds revision adds the source and the activity of a value and registers the detection.

The migration is registered pending when there are samples stored before the revision, and executed on a database
without any. The downgrade deletes the detected values, which are derived from the activities.
"""

import uuid
from datetime import date

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "f7ee54cd9e8e"
_REVISION = "8630bb8a0dbd"
_DETECTION_MIGRATION_ID = 23


def _detection_row(engine) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            sa.text("SELECT name, executed FROM migrations WHERE id = :id"), {"id": _DETECTION_MIGRATION_ID}
        )
        found = row.mappings().one_or_none()
    return dict(found) if found is not None else None


def _insert_user(engine) -> uuid.UUID:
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
    return user_id


def _insert_activity(engine, user_id: uuid.UUID) -> uuid.UUID:
    activity_id = uuid.uuid4()
    with engine.begin() as connection:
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
    return activity_id


def _insert_samples(engine, activity_id: uuid.UUID) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text("INSERT INTO activity_samples (activity_id, offsets_ms) VALUES (:id, ARRAY[0])"),
            {"id": activity_id},
        )


def _insert_threshold(
    engine, user_id: uuid.UUID, day: date, *, source: str | None = None, activity_id: uuid.UUID | None = None
) -> uuid.UUID:
    """Insert a value; the source column exists from the revision on, and ``None`` leaves it to its default."""
    threshold_id = uuid.uuid4()
    params: dict[str, object] = {"id": threshold_id, "user_id": user_id, "day": day}
    if source is None:
        statement = sa.text(
            "INSERT INTO training_thresholds (id, user_id, metric, sport, value, effective_from) "
            "VALUES (:id, :user_id, 'threshold_hr', 'run', 170, :day)"
        )
    else:
        statement = sa.text(
            "INSERT INTO training_thresholds (id, user_id, metric, sport, value, effective_from, source, activity_id) "
            "VALUES (:id, :user_id, 'threshold_hr', 'run', 170, :day, :source, :activity_id)"
        )
        params |= {"source": source, "activity_id": activity_id}
    with engine.begin() as connection:
        connection.execute(statement, params)
    return threshold_id


def _columns(engine) -> dict[str, dict]:
    return {column["name"]: column for column in sa.inspect(engine).get_columns("training_thresholds")}


def test_the_upgrade_registers_the_migration_as_pending_on_a_database_with_samples(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_samples(upgrade_db, _insert_activity(upgrade_db, _insert_user(upgrade_db)))
    assert _detection_row(upgrade_db) is None

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _detection_row(upgrade_db) == {"name": "v2027.1.0", "executed": False}


def test_the_upgrade_registers_the_migration_executed_on_a_database_without_samples(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _detection_row(upgrade_db) == {"name": "v2027.1.0", "executed": True}


def test_the_upgrade_adds_the_columns_and_the_index_and_marks_existing_values_as_entered(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    threshold_id = _insert_threshold(upgrade_db, _insert_user(upgrade_db), date(2025, 1, 1))

    alembic_chain.upgrade(upgrade_db, _REVISION)

    columns = _columns(upgrade_db)
    assert (columns["source"]["nullable"], columns["activity_id"]["nullable"]) == (False, True)
    assert "ix_training_thresholds_activity_id" in {
        index["name"] for index in sa.inspect(upgrade_db).get_indexes("training_thresholds")
    }
    with upgrade_db.connect() as connection:
        row = connection.execute(
            sa.text("SELECT source, activity_id FROM training_thresholds WHERE id = :id"), {"id": threshold_id}
        ).one()
    assert tuple(row) == ("entered", None)


def test_a_detected_value_needs_an_activity_and_an_entered_one_cannot_have_one(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    activity_id = _insert_activity(upgrade_db, user_id)

    _insert_threshold(upgrade_db, user_id, date(2025, 1, 1), source="detected", activity_id=activity_id)
    with pytest.raises(IntegrityError):
        _insert_threshold(upgrade_db, user_id, date(2025, 2, 1), source="detected")
    with pytest.raises(IntegrityError):
        _insert_threshold(upgrade_db, user_id, date(2025, 3, 1), source="entered", activity_id=activity_id)
    with pytest.raises(IntegrityError):
        _insert_threshold(upgrade_db, user_id, date(2025, 4, 1), source="measured")


def test_deleting_the_activity_deletes_the_detected_value(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    activity_id = _insert_activity(upgrade_db, user_id)
    _insert_threshold(upgrade_db, user_id, date(2025, 1, 1), source="detected", activity_id=activity_id)

    with upgrade_db.begin() as connection:
        connection.execute(sa.text("DELETE FROM activities WHERE id = :id"), {"id": activity_id})

    with upgrade_db.connect() as connection:
        assert connection.execute(sa.text("SELECT count(*) FROM training_thresholds")).scalar_one() == 0


def test_the_downgrade_deletes_the_migration_row(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _detection_row(upgrade_db) is None


def test_the_downgrade_deletes_the_detected_values_keeps_the_entered_ones_and_drops_the_columns(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    activity_id = _insert_activity(upgrade_db, user_id)
    entered = _insert_threshold(upgrade_db, user_id, date(2025, 1, 1))
    _insert_threshold(upgrade_db, user_id, date(2025, 2, 1), source="detected", activity_id=activity_id)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    with upgrade_db.connect() as connection:
        remaining = connection.execute(sa.text("SELECT id FROM training_thresholds")).scalars().all()
    assert remaining == [entered]
    assert {"source", "activity_id"}.isdisjoint(_columns(upgrade_db))
    assert "ix_training_thresholds_activity_id" not in {
        index["name"] for index in sa.inspect(upgrade_db).get_indexes("training_thresholds")
    }
