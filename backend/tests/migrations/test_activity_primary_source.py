"""The primary-source revision marks one source per activity: the best, never Strava's over a manual entry."""

import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "7a1c4e9d52b8"
_REVISION = "b3d8f60a271e"
_FIRST = datetime(2026, 1, 1, tzinfo=UTC)


def _insert_activity(
    connection, user_id: uuid.UUID, sources: list[tuple[str, int]], *, apart: timedelta = timedelta(days=1)
) -> None:
    """Store an activity with sources of a kind and a precedence, which arrived a day apart in the given order."""
    activity_id = uuid.uuid4()
    connection.execute(
        sa.text(
            "INSERT INTO activities (id, user_id, distance, activity_type, start_time, end_time, created_at, "
            "updated_at, visibility, total_elapsed_time, total_timer_time, "
            "hide_start_time, hide_location, hide_map, hide_hr, "
            "hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, hide_laps, hide_workout_sets_steps, "
            "hide_gear, hide_calories, is_hidden) VALUES (:id, :user_id, 0, 1, now(), now(), now(), :updated_at, 0, 0, "
            "0, false, false, false, false, false, false, false, false, false, false, false, false, false, false)"
        ),
        {"id": activity_id, "user_id": user_id, "updated_at": _FIRST},
    )
    for day, (kind, precedence) in enumerate(sources):
        connection.execute(
            sa.text(
                "INSERT INTO activity_sources (id, activity_id, user_id, kind, external_id, file_sha256, precedence, "
                "received_at) VALUES (:id, :activity_id, :user_id, :kind, :external_id, :file_sha256, :precedence, "
                ":received_at)"
            ),
            {
                "id": uuid.uuid4(),
                "activity_id": activity_id,
                "user_id": user_id,
                "kind": kind,
                "external_id": uuid.uuid4().hex if kind in ("garmin", "strava") else None,
                "file_sha256": uuid.uuid4().hex * 2 if kind == "file" else None,
                "precedence": precedence,
                "received_at": _FIRST + day * apart,
            },
        )


def test_the_upgrade_marks_one_source_per_activity(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    user_id = uuid.uuid4()
    with upgrade_db.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', 'ada', 'ada@example.com', 'us', true, false, true, 'female', 'regular', "
                "'monday', 'metric', 'euro')"
            ),
            {"id": user_id},
        )
        _insert_activity(connection, user_id, [("strava", 0)])
        _insert_activity(connection, user_id, [("strava", 0), ("file", 1), ("garmin", 2)])
        _insert_activity(connection, user_id, [("garmin", 2), ("file", 2)])
        _insert_activity(connection, user_id, [("manual", -1), ("strava", 0)])
        # A Garmin data export stores the file and the Garmin activity it is of in one transaction.
        for _ in range(20):
            _insert_activity(connection, user_id, [("file", 2), ("garmin", 2)], apart=timedelta(0))
        before = connection.execute(sa.text("SELECT id, version FROM activities ORDER BY id")).all()

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        rows = connection.execute(
            sa.text(
                "SELECT array_agg(kind ORDER BY received_at, kind), array_agg(kind) FILTER (WHERE is_primary) "
                "FROM activity_sources GROUP BY activity_id"
            )
        ).all()
        after = connection.execute(sa.text("SELECT id, version FROM activities ORDER BY id")).all()
        unstamped = connection.scalar(
            sa.text("SELECT count(*) FROM activities WHERE updated_at = :first"), {"first": _FIRST}
        )
    assert (after, unstamped) == (before, 0)
    assert sorted((tuple(kinds), tuple(primary)) for kinds, primary in rows) == [
        *[(("file", "garmin"), ("file",))] * 20,
        (("garmin", "file"), ("garmin",)),
        (("manual", "strava"), ("manual",)),
        (("strava",), ("strava",)),
        (("strava", "file", "garmin"), ("garmin",)),
    ]

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert "is_primary" not in {column["name"] for column in sa.inspect(upgrade_db).get_columns("activity_sources")}
