"""The training load days revision gives every user a computation row: current for a user without an activity, never
computed for a user with activities, whose days the training load sweep computes. Its downgrade drops both tables."""

import uuid
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "c6f1b8e3a924"
_REVISION = "d4a9e2c7f135"


def _insert_user(engine) -> uuid.UUID:
    """Store one user and return their id."""
    user_id = uuid.uuid4()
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
    return user_id


def _insert_activity(engine, user_id: uuid.UUID) -> None:
    """Store one activity of a user."""
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activities (id, user_id, distance, activity_type, start_time, end_time, created_at, "
                "visibility, total_elapsed_time, total_timer_time, hide_start_time, hide_location, hide_map, hide_hr, "
                "hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, hide_laps, hide_workout_sets_steps, "
                "hide_gear, hide_calories, is_hidden) VALUES (:id, :user_id, 0, 1, now(), now(), "
                "now(), 0, 0, 0, false, false, false, false, false, false, false, false, false, false, false, false, "
                "false, false)"
            ),
            {"id": uuid.uuid4(), "user_id": user_id},
        )


def _computations(engine) -> dict[uuid.UUID, tuple[int, int | None, bool]]:
    with engine.connect() as connection:
        rows = connection.execute(
            sa.text(
                "SELECT user_id, requested_version, computed_version, computed_at IS NOT NULL "
                "FROM training_load_computations"
            )
        ).all()
    return {row[0]: (row[1], row[2], row[3]) for row in rows}


def test_a_user_without_activities_starts_current_and_one_with_activities_never_computed(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    idle, active = _insert_user(upgrade_db), _insert_user(upgrade_db)
    _insert_activity(upgrade_db, active)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    computations = _computations(upgrade_db)
    assert computations[idle] == (1, 1, True)
    assert computations[active] == (1, None, False)


_AT = datetime(2026, 12, 21, tzinfo=UTC)


@pytest.mark.parametrize(
    ("version", "at", "constraint"),
    [
        pytest.param(2, _AT, "ck_training_load_computations_computed_not_ahead", id="computed ahead"),
        pytest.param(1, None, "ck_training_load_computations_computed_together", id="version without time"),
        pytest.param(None, _AT, "ck_training_load_computations_computed_together", id="time without version"),
    ],
)
def test_the_database_refuses_an_inconsistent_computation(upgrade_db, version, at, constraint):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)

    with pytest.raises(IntegrityError, match=constraint), upgrade_db.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO training_load_computations (user_id, requested_version, computed_version, computed_at) "
                "VALUES (:user_id, 1, :version, :at)"
            ),
            {"user_id": user_id, "version": version, "at": at},
        )


def test_the_downgrade_drops_the_tables(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    tables = set(sa.inspect(upgrade_db).get_table_names())
    assert not {"training_load_days", "training_load_computations"} & tables
