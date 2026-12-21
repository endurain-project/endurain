"""The effort paced heart rate revision leaves every existing effort without meters or moving seconds, and the database
refuses one without the other or both without a histogram; its downgrade drops the columns and leaves no effort at the
version that computed them."""

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "e6b3d9f1a572"
_REVISION = "f3c8a5d2e947"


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


def test_the_upgrade_leaves_every_existing_effort_without_meters_or_moving_seconds(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_effort(upgrade_db, *_insert_activity(upgrade_db))

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        rows = connection.execute(
            sa.text("SELECT hr_seconds, hr_graded_meters, hr_moving_seconds FROM training_activity_efforts")
        ).all()
    assert [tuple(row) for row in rows] == [([3600.0], None, None)]


@pytest.mark.parametrize(
    ("statement", "constraint"),
    [
        (
            "UPDATE training_activity_efforts SET hr_graded_meters = ARRAY[10800.0]",
            "ck_training_activity_efforts_hr_paced_together",
        ),
        (
            "UPDATE training_activity_efforts SET hr_moving_seconds = ARRAY[3600.0]",
            "ck_training_activity_efforts_hr_paced_together",
        ),
        (
            "UPDATE training_activity_efforts SET hr_min_bpm = NULL, hr_seconds = NULL, "
            "hr_graded_meters = ARRAY[10800.0], hr_moving_seconds = ARRAY[3600.0]",
            "ck_training_activity_efforts_hr_paced_with_histogram",
        ),
    ],
)
def test_the_database_refuses_meters_and_moving_seconds_that_do_not_go_together(upgrade_db, statement, constraint):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    _insert_effort(upgrade_db, *_insert_activity(upgrade_db))

    with pytest.raises(IntegrityError, match=constraint), upgrade_db.begin() as connection:
        connection.execute(sa.text(statement))


def test_the_downgrade_drops_the_columns(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    columns = {column["name"] for column in sa.inspect(upgrade_db).get_columns("training_activity_efforts")}
    assert columns.isdisjoint({"hr_graded_meters", "hr_moving_seconds"})


@pytest.mark.parametrize(("version", "expected"), [(1, 1), (2, 2), (3, 2)])
def test_the_downgrade_leaves_no_effort_at_the_version_that_computes_the_columns(upgrade_db, version, expected):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    _insert_effort(upgrade_db, *_insert_activity(upgrade_db))
    with upgrade_db.begin() as connection:
        connection.execute(sa.text("UPDATE training_activity_efforts SET effort_version = :v"), {"v": version})

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    with upgrade_db.connect() as connection:
        versions = connection.execute(sa.text("SELECT effort_version FROM training_activity_efforts")).scalars().all()
    assert versions == [expected]
