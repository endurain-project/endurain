"""The effort normalized graded speed revision leaves every existing effort without a normalized speed or moving time,
and the database refuses one without the other; its downgrade restores the mean speed column empty and leaves no effort
at the version that computes the new columns."""

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "a2d7c4e9b516"
_REVISION = "c6f1b8e3a924"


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
    """Store an effort with a mean speed of 3 m/s, written before the revision."""
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO training_activity_efforts (activity_id, user_id, graded_speed, effort_version) "
                "VALUES (:activity_id, :user_id, 3.0, 4)"
            ),
            {"activity_id": activity_id, "user_id": user_id},
        )


def _columns(engine) -> set[str]:
    return {column["name"] for column in sa.inspect(engine).get_columns("training_activity_efforts")}


def test_the_upgrade_replaces_the_mean_speed_with_empty_new_columns(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_effort(upgrade_db, *_insert_activity(upgrade_db))

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        rows = connection.execute(
            sa.text("SELECT normalized_graded_speed, moving_seconds, effort_version FROM training_activity_efforts")
        ).all()
    assert [tuple(row) for row in rows] == [(None, None, 4)]
    assert "graded_speed" not in _columns(upgrade_db)


@pytest.mark.parametrize(
    ("speed", "seconds"), [pytest.param(3.0, None, id="speed alone"), pytest.param(None, 600.0, id="time alone")]
)
def test_the_database_refuses_a_speed_without_its_moving_time(upgrade_db, speed, seconds):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id, activity_id = _insert_activity(upgrade_db)

    with (
        pytest.raises(IntegrityError, match="ck_training_activity_efforts_speed_with_moving_seconds"),
        upgrade_db.begin() as connection,
    ):
        connection.execute(
            sa.text(
                "INSERT INTO training_activity_efforts "
                "(activity_id, user_id, normalized_graded_speed, moving_seconds, effort_version) "
                "VALUES (:activity_id, :user_id, :speed, :seconds, 5)"
            ),
            {"activity_id": activity_id, "user_id": user_id, "speed": speed, "seconds": seconds},
        )


def test_the_downgrade_restores_the_mean_speed_column_empty(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id, activity_id = _insert_activity(upgrade_db)
    with upgrade_db.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO training_activity_efforts "
                "(activity_id, user_id, normalized_graded_speed, moving_seconds, effort_version) "
                "VALUES (:activity_id, :user_id, 3.2, 3600.0, 5)"
            ),
            {"activity_id": activity_id, "user_id": user_id},
        )

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    columns = _columns(upgrade_db)
    assert "graded_speed" in columns
    assert not {"normalized_graded_speed", "moving_seconds"} & columns
    with upgrade_db.connect() as connection:
        assert connection.execute(sa.text("SELECT graded_speed FROM training_activity_efforts")).scalar_one() is None


@pytest.mark.parametrize(("version", "expected"), [(2, 2), (3, 3), (4, 3), (5, 3)])
def test_the_downgrade_leaves_no_effort_at_a_version_the_downgraded_code_counts_as_current(
    upgrade_db, version, expected
):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id, activity_id = _insert_activity(upgrade_db)
    with upgrade_db.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO training_activity_efforts (activity_id, user_id, effort_version) "
                "VALUES (:activity_id, :user_id, :version)"
            ),
            {"activity_id": activity_id, "user_id": user_id, "version": version},
        )

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    with upgrade_db.connect() as connection:
        versions = connection.execute(sa.text("SELECT effort_version FROM training_activity_efforts")).scalars().all()
    assert versions == [expected]
