"""The manual activity sources revision admits a manual kind and channel with no identity; its downgrade removes it."""

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "277505822c77"
_REVISION = "d4b8a1e7c935"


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


def _insert_source(
    engine,
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    kind: str = "manual",
    precedence: int = -1,
    channel: str | None = "manual",
    external_id: str | None = None,
) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activity_sources (id, activity_id, user_id, kind, external_id, precedence, channel) "
                "VALUES (:id, :activity_id, :user_id, :kind, :external_id, :precedence, :channel)"
            ),
            {
                "id": uuid.uuid4(),
                "activity_id": activity_id,
                "user_id": user_id,
                "kind": kind,
                "external_id": external_id,
                "precedence": precedence,
                "channel": channel,
            },
        )


def _sources(engine, activity_id: uuid.UUID) -> list[dict]:
    with engine.connect() as connection:
        rows = connection.execute(
            sa.text(
                "SELECT kind, external_id, file_sha256, session_start, precedence, channel FROM activity_sources "
                "WHERE activity_id = :id ORDER BY kind"
            ),
            {"id": activity_id},
        ).mappings()
        return [dict(row) for row in rows]


def _one(engine, sql: str):
    with engine.connect() as connection:
        return connection.execute(sa.text(sql)).scalar_one()


def test_the_upgrade_stores_a_manual_source_with_no_identity(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    activity_id = _insert_activity(upgrade_db, user_id)

    _insert_source(upgrade_db, activity_id, user_id)

    assert _sources(upgrade_db, activity_id) == [
        {
            "kind": "manual",
            "external_id": None,
            "file_sha256": None,
            "session_start": None,
            "precedence": -1,
            "channel": "manual",
        }
    ]


def test_the_upgrade_holds_one_manual_source_per_activity(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    activity_id = _insert_activity(upgrade_db, user_id)
    other_id = _insert_activity(upgrade_db, user_id)
    _insert_source(upgrade_db, activity_id, user_id)

    _insert_source(upgrade_db, other_id, user_id)
    with pytest.raises(IntegrityError):
        _insert_source(upgrade_db, activity_id, user_id)


def test_the_upgrade_refuses_a_manual_source_with_an_identity(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    activity_id = _insert_activity(upgrade_db, user_id)

    with pytest.raises(IntegrityError):
        _insert_source(upgrade_db, activity_id, user_id, external_id="1")


def test_the_upgrade_still_requires_an_identity_of_a_provider_source(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    activity_id = _insert_activity(upgrade_db, user_id)

    with pytest.raises(IntegrityError):
        _insert_source(upgrade_db, activity_id, user_id, kind="strava", precedence=0, channel="strava_sync")


def test_the_upgrade_refuses_a_kind_or_channel_outside_the_lists(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    activity_id = _insert_activity(upgrade_db, user_id)

    with pytest.raises(IntegrityError):
        _insert_source(upgrade_db, activity_id, user_id, kind="other")
    with pytest.raises(IntegrityError):
        _insert_source(upgrade_db, activity_id, user_id, channel="other")


def test_the_upgrade_updates_the_column_comments(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    columns = {column["name"]: column for column in sa.inspect(upgrade_db).get_columns("activity_sources")}

    assert "manual" in columns["kind"]["comment"]
    assert "manual" in columns["channel"]["comment"]
    assert "-1 manual" in columns["precedence"]["comment"]


def test_the_manual_source_is_not_known_before_the_upgrade(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    user_id = _insert_user(upgrade_db)
    activity_id = _insert_activity(upgrade_db, user_id)

    with pytest.raises(IntegrityError):
        _insert_source(upgrade_db, activity_id, user_id)


def test_the_downgrade_gives_an_unknown_source_to_an_activity_left_with_none(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    only_manual = _insert_activity(upgrade_db, user_id)
    _insert_source(upgrade_db, only_manual, user_id)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _sources(upgrade_db, only_manual) == [
        {
            "kind": "unknown",
            "external_id": None,
            "file_sha256": None,
            "session_start": None,
            "precedence": 2,
            "channel": None,
        }
    ]


def test_the_downgrade_keeps_the_other_sources_of_an_activity(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    with_strava = _insert_activity(upgrade_db, user_id)
    _insert_source(upgrade_db, with_strava, user_id)
    _insert_source(
        upgrade_db, with_strava, user_id, kind="strava", precedence=0, channel="strava_sync", external_id="7"
    )

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert [source["kind"] for source in _sources(upgrade_db, with_strava)] == ["strava"]


def test_the_downgrade_restores_the_constraints_and_drops_the_index(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)
    user_id = _insert_user(upgrade_db)
    activity_id = _insert_activity(upgrade_db, user_id)

    indexes = {index["name"] for index in sa.inspect(upgrade_db).get_indexes("activity_sources")}
    with pytest.raises(IntegrityError):
        _insert_source(upgrade_db, activity_id, user_id)
    with pytest.raises(IntegrityError):
        _insert_source(upgrade_db, activity_id, user_id, kind="unknown", precedence=2, channel="manual")

    assert "uq_activity_sources_manual" not in indexes
    assert "uq_activity_sources_unknown" in indexes
    assert _one(upgrade_db, "SELECT count(*) FROM activity_sources") == 0
