"""The effort heart rate rejected revision marks every existing effort as not rejected, and the database refuses a
rejected heart rate that keeps a histogram; its downgrade drops the column."""

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "c4e8a1f6b370"
_REVISION = "d7a2f9c4b813"


def _insert_activity(engine) -> tuple[uuid.UUID, uuid.UUID]:
    """Store one user and one activity of theirs, and return both ids."""
    user_id = uuid.uuid4()
    activity_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', :username, :email, 'us', true, false, true, 'female', 'regular', "
                "'monday', 'metric', 'euro')"
            ),
            {"id": user_id, "username": f"ada-{user_id.hex[:8]}", "email": f"{user_id.hex[:8]}@example.com"},
        )
        connection.execute(
            sa.text(
                "INSERT INTO activities (id, user_id, distance, activity_type, start_time, end_time, created_at, "
                "visibility, total_elapsed_time, total_timer_time, hide_start_time, hide_location, hide_map, hide_hr, "
                "hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, hide_laps, hide_workout_sets_steps, "
                "hide_gear, hide_calories, is_hidden) VALUES (:id, :user_id, 0, 1, now(), now(), "
                "now(), 0, 0, 0, false, false, false, false, false, false, false, false, false, false, false, false, "
                "false, false)"
            ),
            {"id": activity_id, "user_id": user_id},
        )
    return user_id, activity_id


def _insert_effort(engine, user_id: uuid.UUID, activity_id: uuid.UUID) -> None:
    """Store an effort with an hour at 150 bpm, written before the revision."""
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO training_activity_efforts (activity_id, user_id, hr_min_bpm, hr_seconds, effort_version) "
                "VALUES (:activity_id, :user_id, 150, ARRAY[3600.0]::real[], 2)"
            ),
            {"activity_id": activity_id, "user_id": user_id},
        )


def test_the_upgrade_marks_every_existing_effort_as_not_rejected(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_effort(upgrade_db, *_insert_activity(upgrade_db))

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        rejected = connection.execute(sa.text("SELECT hr_rejected FROM training_activity_efforts")).scalars().all()
    assert rejected == [False]


def test_the_database_refuses_a_rejected_heart_rate_with_a_histogram(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id, activity_id = _insert_activity(upgrade_db)

    with (
        pytest.raises(IntegrityError, match="ck_training_activity_efforts_hr_rejected_without_histogram"),
        upgrade_db.begin() as connection,
    ):
        connection.execute(
            sa.text(
                "INSERT INTO training_activity_efforts (activity_id, user_id, hr_min_bpm, hr_seconds, effort_version, "
                "hr_rejected) VALUES (:activity_id, :user_id, 150, ARRAY[3600.0]::real[], 2, true)"
            ),
            {"activity_id": activity_id, "user_id": user_id},
        )


def test_the_downgrade_drops_the_column(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    columns = {column["name"] for column in sa.inspect(upgrade_db).get_columns("training_activity_efforts")}
    assert "hr_rejected" not in columns
