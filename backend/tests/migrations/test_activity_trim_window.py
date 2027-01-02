"""The trim window revision adds the two bounds to ``activities``, both NULL, with a check that they are one window."""

import uuid

import pytest
import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "c7a15e2b9d40"
_REVISION = "3c1f8b47ae09"

_COLUMNS = ("trim_start_ms", "trim_end_ms")
_CHECKS = {"ck_activities_trim_bounds_together", "ck_activities_trim_bounds_ordered"}


def _insert_user(engine) -> uuid.UUID:
    user_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', :username, :email, 'us', true, false, true, 'female', 'regular', "
                "'monday', 'metric', 'euro')"
            ),
            {"id": user_id, "username": f"u{user_id.hex[:12]}", "email": f"{user_id.hex[:12]}@example.com"},
        )
    return user_id


def _insert_activity(engine, user_id: uuid.UUID, start: int | None, end: int | None) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activities (id, user_id, name, distance, activity_type, start_time, end_time, "
                "created_at, visibility, total_elapsed_time, total_timer_time, hide_start_time, hide_location, "
                "hide_map, hide_hr, hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, hide_laps, "
                "hide_workout_sets_steps, hide_gear, hide_calories, hide_photos, excluded_from_thresholds, "
                "is_hidden, trim_start_ms, trim_end_ms) "
                "VALUES (:id, :user_id, 'ride', 0, 1, now(), now(), now(), 0, 0, 0, false, false, false, false, "
                "false, false, false, false, false, false, false, false, false, false, false, false, "
                ":start, :end)"
            ),
            {"id": uuid.uuid4(), "user_id": user_id, "start": start, "end": end},
        )


def _columns(engine) -> dict[str, dict]:
    return {column["name"]: column for column in sa.inspect(engine).get_columns("activities")}


def _checks(engine) -> set[str]:
    return {constraint["name"] for constraint in sa.inspect(engine).get_check_constraints("activities")}


class TestUpgrade:
    def test_both_bounds_are_added_nullable_and_commented(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
        assert not set(_COLUMNS) & set(_columns(upgrade_db))

        alembic_chain.upgrade(upgrade_db, _REVISION)

        columns = _columns(upgrade_db)
        for name in _COLUMNS:
            # Offsets are counted in milliseconds, so the bounds hold the offsets column's own range.
            assert isinstance(columns[name]["type"], sa.Integer)
            # Nothing supplies a value, so a row that predates the revision reads as untrimmed.
            assert columns[name]["nullable"] is True
            assert columns[name]["default"] is None
            assert "from the start" in columns[name]["comment"]
        assert _checks(upgrade_db) >= _CHECKS

    def test_the_bounds_hold_the_range_of_sample_offsets(self, upgrade_db):
        """The widest window an activity can ask for is the whole range of the offsets column."""
        alembic_chain.upgrade(upgrade_db, _REVISION)
        user_id = _insert_user(upgrade_db)

        _insert_activity(upgrade_db, user_id, -(2**31), 2**31 - 1)

    def test_a_window_and_no_window_are_both_allowed(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _REVISION)
        user_id = _insert_user(upgrade_db)

        _insert_activity(upgrade_db, user_id, 1000, 60_000)
        _insert_activity(upgrade_db, user_id, None, None)
        # A window of one instant is a window: the bounds are inclusive at both ends.
        _insert_activity(upgrade_db, user_id, 1000, 1000)


class TestChecks:
    def test_a_window_needs_both_bounds(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _REVISION)
        user_id = _insert_user(upgrade_db)

        with pytest.raises(sa.exc.IntegrityError):
            _insert_activity(upgrade_db, user_id, 1000, None)
        with pytest.raises(sa.exc.IntegrityError):
            _insert_activity(upgrade_db, user_id, None, 60_000)

    def test_the_bounds_cannot_cross(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _REVISION)
        user_id = _insert_user(upgrade_db)

        with pytest.raises(sa.exc.IntegrityError):
            _insert_activity(upgrade_db, user_id, 5000, 4000)


def test_the_downgrade_drops_both_bounds_and_their_checks(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert not set(_COLUMNS) & set(_columns(upgrade_db))
    assert not _CHECKS & _checks(upgrade_db)
