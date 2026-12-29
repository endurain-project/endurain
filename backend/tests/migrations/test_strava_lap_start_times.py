"""The Strava lap revision moves laps stored at their local time to the UTC time they started at."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "6f1c3a9e7d24"
_REVISION = "4e7a2c9f1d63"
_START = datetime(2026, 3, 10, 8, tzinfo=UTC)
_STAMP = datetime(2026, 3, 11, tzinfo=UTC)
#: Seconds from the activity's start each of its laps starts at.
_LAPS = (0, 600, 1300)


def _insert_user(connection) -> uuid.UUID:
    user_id = uuid.uuid4()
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


def _insert_activity(connection, user_id: uuid.UUID, gap: timedelta, *, kind: str = "strava") -> uuid.UUID:
    """Store an activity whose data came from a source, with laps stored a gap after the time they started at."""
    activity_id = uuid.uuid4()
    connection.execute(
        sa.text(
            "INSERT INTO activities (id, user_id, distance, activity_type, start_time, end_time, created_at, "
            "updated_at, visibility, total_elapsed_time, total_timer_time, "
            "hide_start_time, hide_location, hide_map, hide_hr, "
            "hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, hide_laps, hide_workout_sets_steps, "
            "hide_gear, hide_calories, is_hidden) VALUES (:id, :user_id, 0, 1, :start, :start, :stamp, :stamp, 0, 0, "
            "0, false, false, false, false, false, false, false, false, false, false, false, false, false, false)"
        ),
        {"id": activity_id, "user_id": user_id, "start": _START, "stamp": _STAMP},
    )
    # A Garmin activity attached to a Strava one: only the primary source says whose laps they are.
    for source in {kind, "strava"}:
        connection.execute(
            sa.text(
                "INSERT INTO activity_sources (id, activity_id, user_id, kind, external_id, precedence, received_at, "
                "is_primary) VALUES (:id, :activity_id, :user_id, :kind, :external_id, 0, :stamp, :is_primary)"
            ),
            {
                "id": uuid.uuid4(),
                "activity_id": activity_id,
                "user_id": user_id,
                "kind": source,
                "external_id": uuid.uuid4().hex,
                "stamp": _STAMP,
                "is_primary": source == kind,
            },
        )
    for seconds in _LAPS:
        connection.execute(
            sa.text("INSERT INTO activity_laps (id, activity_id, start_time) VALUES (:id, :activity_id, :start)"),
            {"id": uuid.uuid4(), "activity_id": activity_id, "start": _START + timedelta(seconds=seconds) + gap},
        )
    return activity_id


def _lap_gaps(engine, activity_id: uuid.UUID) -> set[timedelta]:
    """Return how far the activity's laps are from the time they started at."""
    with engine.connect() as connection:
        starts = connection.scalars(
            sa.text("SELECT start_time FROM activity_laps WHERE activity_id = :id ORDER BY start_time"),
            {"id": activity_id},
        ).all()
    return {start - _START - timedelta(seconds=seconds) for start, seconds in zip(starts, _LAPS, strict=True)}


def _is_stamped(engine, activity_id: uuid.UUID) -> bool:
    with engine.connect() as connection:
        return connection.scalar(
            sa.text("SELECT updated_at > :stamp FROM activities WHERE id = :id"), {"id": activity_id, "stamp": _STAMP}
        )


@pytest.mark.parametrize(
    "gap",
    [
        timedelta(hours=1),
        timedelta(hours=-8),
        timedelta(hours=5, minutes=45),
        timedelta(hours=14),
        timedelta(hours=-3, seconds=-20),
    ],
)
def test_the_laps_of_a_strava_activity_start_with_it(upgrade_db, gap):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    with upgrade_db.begin() as connection:
        activity_id = _insert_activity(connection, _insert_user(connection), gap)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    # What is left of the gap is what the first lap itself started after the activity.
    (left,) = _lap_gaps(upgrade_db, activity_id)
    assert abs(left) <= timedelta(seconds=20)
    assert _is_stamped(upgrade_db, activity_id)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)
    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _lap_gaps(upgrade_db, activity_id) == {left}


@pytest.mark.parametrize(
    ("gap", "kind", "logged"),
    [
        pytest.param(timedelta(0), "strava", False, id="already-utc"),
        pytest.param(timedelta(hours=1), "garmin", False, id="laps-of-another-source"),
        pytest.param(timedelta(hours=1, minutes=7), "strava", True, id="no-time-zone-has-this-offset"),
        pytest.param(timedelta(hours=15), "strava", True, id="beyond-every-time-zone"),
    ],
)
def test_other_laps_are_left_alone(upgrade_db, caplog, gap, kind, logged):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    with upgrade_db.begin() as connection:
        activity_id = _insert_activity(connection, _insert_user(connection), gap, kind=kind)

    with caplog.at_level(logging.WARNING, logger="alembic"):
        alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _lap_gaps(upgrade_db, activity_id) == {gap}
    assert not _is_stamped(upgrade_db, activity_id)
    assert (str(activity_id) in caplog.text) is logged
