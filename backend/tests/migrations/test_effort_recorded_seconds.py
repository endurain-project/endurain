"""The effort recorded seconds revision leaves every existing effort, histogram included, without a recorded time, and
the database refuses a recorded time without a histogram; its downgrade drops the column and leaves no effort at the
version that computed it."""

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "f3c8a5d2e947"
_REVISION = "a2d7c4e9b516"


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
                "VALUES (:activity_id, :user_id, 150, ARRAY[3600.0]::real[], 3)"
            ),
            {"activity_id": activity_id, "user_id": user_id},
        )


def test_the_upgrade_leaves_every_existing_effort_without_a_recorded_time(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_effort(upgrade_db, *_insert_activity(upgrade_db))

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        rows = connection.execute(
            sa.text("SELECT hr_seconds, recorded_seconds, effort_version FROM training_activity_efforts")
        ).all()
    assert [tuple(row) for row in rows] == [([3600.0], None, 3)]


def test_the_database_refuses_a_recorded_time_without_a_histogram(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    _insert_effort(upgrade_db, *_insert_activity(upgrade_db))

    with (
        pytest.raises(IntegrityError, match="ck_training_activity_efforts_recorded_with_histogram"),
        upgrade_db.begin() as connection,
    ):
        connection.execute(
            sa.text(
                "UPDATE training_activity_efforts SET hr_min_bpm = NULL, hr_seconds = NULL, recorded_seconds = 3600.0"
            )
        )


def test_the_downgrade_drops_the_column(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    columns = {column["name"] for column in sa.inspect(upgrade_db).get_columns("training_activity_efforts")}
    assert "recorded_seconds" not in columns


@pytest.mark.parametrize(("version", "expected"), [(2, 2), (3, 3), (4, 3)])
def test_the_downgrade_leaves_no_effort_at_the_version_that_computes_the_column(upgrade_db, version, expected):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    _insert_effort(upgrade_db, *_insert_activity(upgrade_db))
    with upgrade_db.begin() as connection:
        connection.execute(sa.text("UPDATE training_activity_efforts SET effort_version = :v"), {"v": version})

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    with upgrade_db.connect() as connection:
        versions = connection.execute(sa.text("SELECT effort_version FROM training_activity_efforts")).scalars().all()
    assert versions == [expected]
