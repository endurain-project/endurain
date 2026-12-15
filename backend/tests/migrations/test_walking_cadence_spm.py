"""The walking cadence revision stores the cadence of walks, hikes and snowshoeing in steps per minute, as running is,
and its downgrade halves it back to one leg's rate."""

import json
import uuid

import pytest
import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "f2a6c9d41b37"
_REVISION = "a7d3e91c5b20"
_USER = uuid.UUID("00000000-0000-0000-0000-000000000001")
_WALK, _HIKE, _INDOOR_WALK, _SNOWSHOE, _RUN, _RIDE = 11, 12, 31, 44, 1, 4


def _insert_user(engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', 'ada', 'ada@example.com', 'us', true, false, "
                "true, 'female', 'regular', 'monday', 'metric', 'euro')"
            ).bindparams(id=_USER)
        )


def _insert_activity(engine, activity_type: int, average_cad: int | None = 56, max_cad: int | None = 60) -> uuid.UUID:
    """Insert an activity with a lap, samples and an old cadence stream, all at one leg's rate."""
    activity_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activities (id, user_id, distance, activity_type, start_time, end_time, created_at, "
                "visibility, total_elapsed_time, total_timer_time, hide_start_time, hide_location, hide_map, hide_hr, "
                "hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, hide_laps, hide_workout_sets_steps, "
                "hide_gear, hide_calories, is_hidden, average_cad, max_cad) VALUES (:id, :user_id, 0, :type, now(), "
                "now(), now(), 0, 0, 0, false, false, false, false, false, false, false, false, false, false, false, "
                "false, false, false, :average_cad, :max_cad)"
            ).bindparams(id=activity_id, user_id=_USER, type=activity_type, average_cad=average_cad, max_cad=max_cad)
        )
        connection.execute(
            sa.text(
                "INSERT INTO activity_laps (id, activity_id, start_time, avg_cadence, max_cadence, "
                "avg_fractional_cadence, max_fractional_cadence) VALUES (:id, :activity_id, now(), 56, 60, 0.5, NULL)"
            ).bindparams(id=uuid.uuid4(), activity_id=activity_id)
        )
        connection.execute(
            sa.text(
                "INSERT INTO activity_samples (activity_id, offsets_ms, cadence) "
                "VALUES (:activity_id, ARRAY[0, 1000, 2000], ARRAY[55.5, NULL, 58]::real[])"
            ).bindparams(activity_id=activity_id)
        )
        connection.execute(
            sa.text(
                "INSERT INTO activities_streams (id, activity_id, stream_type, stream_waypoints) "
                "VALUES (:id, :activity_id, 3, CAST(:waypoints AS json))"
            ).bindparams(
                id=uuid.uuid4(),
                activity_id=activity_id,
                waypoints=json.dumps([{"time": "t0", "cad": 55}, {"time": "t1", "cad": "n/a"}, {"time": "t2"}]),
            )
        )
    return activity_id


def _cadence(engine, activity_id: uuid.UUID) -> dict:
    with engine.connect() as connection:
        activity = connection.execute(
            sa.text("SELECT average_cad, max_cad FROM activities WHERE id = :id").bindparams(id=activity_id)
        ).one()
        lap = connection.execute(
            sa.text(
                "SELECT avg_cadence, max_cadence, avg_fractional_cadence, max_fractional_cadence FROM activity_laps "
                "WHERE activity_id = :id"
            ).bindparams(id=activity_id)
        ).one()
        samples = connection.execute(
            sa.text("SELECT cadence FROM activity_samples WHERE activity_id = :id").bindparams(id=activity_id)
        ).scalar_one()
        stream = connection.execute(
            sa.text("SELECT stream_waypoints FROM activities_streams WHERE activity_id = :id").bindparams(
                id=activity_id
            )
        ).scalar_one()
    return {
        "activity": tuple(activity),
        "lap": (lap[0], lap[1], None if lap[2] is None else float(lap[2]), lap[3]),
        "samples": samples,
        "stream": [point.get("cad") for point in stream],
    }


_AS_STORED = {
    "activity": (56, 60),
    "lap": (56, 60, 0.5, None),
    "samples": [55.5, None, 58],
    "stream": [55, "n/a", None],
}


@pytest.mark.parametrize("activity_type", [_WALK, _HIKE, _INDOOR_WALK, _SNOWSHOE])
def test_the_upgrade_doubles_the_cadence_of_an_activity_on_foot_everywhere_it_is_stored(upgrade_db, activity_type):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    walk = _insert_activity(upgrade_db, activity_type)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _cadence(upgrade_db, walk) == {
        "activity": (112, 120),
        # The lap's fraction is folded in, as an import folds it: (56 + 0.5) * 2 = 113.
        "lap": (113, 120, None, None),
        "samples": [111, None, 116],
        "stream": [110, "n/a", None],
    }


def test_the_upgrade_leaves_running_cycling_and_a_walk_without_cadence_as_they_are(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    run = _insert_activity(upgrade_db, _RUN)
    ride = _insert_activity(upgrade_db, _RIDE)
    without = _insert_activity(upgrade_db, _WALK, average_cad=None, max_cad=None)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _cadence(upgrade_db, run) == _AS_STORED
    assert _cadence(upgrade_db, ride) == _AS_STORED
    assert _cadence(upgrade_db, without)["activity"] == (None, None)


def test_the_upgrade_says_the_cadence_columns_hold_steps_per_minute_on_foot(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    activities = {column["name"]: column for column in sa.inspect(upgrade_db).get_columns("activities")}
    samples = {column["name"]: column for column in sa.inspect(upgrade_db).get_columns("activity_samples")}
    assert activities["average_cad"]["comment"] == "Average cadence (rpm; spm on foot)"
    assert activities["max_cad"]["comment"] == "Max cadence (rpm; spm on foot)"
    assert samples["cadence"]["comment"] == (
        "Cadence per sample, in rpm (spm on foot); NULL when the activity has none"
    )


def test_the_downgrade_halves_the_cadence_of_an_activity_on_foot_back_to_one_legs_rate(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    walk = _insert_activity(upgrade_db, _WALK)
    ride = _insert_activity(upgrade_db, _RIDE)
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _cadence(upgrade_db, walk) == {
        "activity": (56, 60),
        # The folded fraction does not come back.
        "lap": (56, 60, None, None),
        "samples": [55.5, None, 58],
        "stream": [55, "n/a", None],
    }
    assert _cadence(upgrade_db, ride) == _AS_STORED
