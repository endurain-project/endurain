"""The unknown-source revision gives every activity without a source one that says its recording is unknown."""

import uuid
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "d1e7a39f5c80"
_REVISION = "8b4f2c6e1d93"
_MULTISPORT = 48
_SHA = "a" * 64
_START = datetime(2024, 1, 1, 8, tzinfo=UTC)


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


def _insert_activity(
    engine, user_id: uuid.UUID, *, parent_id: uuid.UUID | None = None, activity_type: int = 1
) -> uuid.UUID:
    activity_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activities (id, user_id, parent_activity_id, distance, activity_type, start_time, "
                "end_time, created_at, visibility, total_elapsed_time, total_timer_time, hide_start_time, "
                "hide_location, hide_map, hide_hr, hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, "
                "hide_laps, hide_workout_sets_steps, hide_gear, is_hidden) VALUES (:id, :user_id, :parent_id, 0, "
                ":type, :start, :start, '2024-02-01T00:00:00Z', 0, 0, 0, false, false, false, false, false, false, "
                "false, false, false, false, false, false, false)"
            ),
            {"id": activity_id, "user_id": user_id, "parent_id": parent_id, "type": activity_type, "start": _START},
        )
    return activity_id


def _insert_source(engine, user_id: uuid.UUID, activity_id: uuid.UUID, **values) -> None:
    row = {"kind": "file", "external_id": None, "file_sha256": None, "session_start": None, "precedence": 2}
    row.update(values)
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activity_sources (id, activity_id, user_id, kind, external_id, file_sha256, "
                "session_start, precedence) VALUES (gen_random_uuid(), :activity_id, :user_id, :kind, :external_id, "
                ":file_sha256, :session_start, :precedence)"
            ),
            {"activity_id": activity_id, "user_id": user_id, **row},
        )


def _sources(engine) -> dict[uuid.UUID, list[tuple]]:
    """Return every source as ``(kind, provider id, file hash, start, precedence, received at)``, by activity."""
    with engine.connect() as connection:
        rows = connection.execute(
            sa.text(
                "SELECT activity_id, kind, external_id, file_sha256, session_start, precedence, received_at "
                "FROM activity_sources"
            )
        ).all()
    found: dict[uuid.UUID, list[tuple]] = {}
    for row in rows:
        found.setdefault(row.activity_id, []).append(
            (row.kind, row.external_id, row.file_sha256, row.session_start, row.precedence, row.received_at)
        )
    return found


class TestTheUpgrade:
    def test_every_activity_without_a_source_takes_one_unknown_source_and_the_others_keep_theirs(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
        user_id = _insert_user(upgrade_db)
        plain = _insert_activity(upgrade_db, user_id)
        parent = _insert_activity(upgrade_db, user_id, activity_type=_MULTISPORT)
        leg = _insert_activity(upgrade_db, user_id, parent_id=parent)
        recorded = _insert_activity(upgrade_db, user_id)
        _insert_source(upgrade_db, user_id, recorded, file_sha256=_SHA, session_start=_START)

        alembic_chain.upgrade(upgrade_db, _REVISION)

        sources = _sources(upgrade_db)
        created = datetime(2024, 2, 1, tzinfo=UTC)
        for activity_id in (plain, parent, leg):
            assert sources[activity_id] == [("unknown", None, None, None, 2, created)]
        assert [source[0] for source in sources[recorded]] == ["file"]

    def test_the_constraints_hold_one_unknown_source_per_activity_with_no_identity_and_many_per_user(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _REVISION)
        user_id = _insert_user(upgrade_db)
        first = _insert_activity(upgrade_db, user_id)
        second = _insert_activity(upgrade_db, user_id)
        third = _insert_activity(upgrade_db, user_id)

        _insert_source(upgrade_db, user_id, first, kind="unknown")
        _insert_source(upgrade_db, user_id, second, kind="unknown")
        with pytest.raises(sa.exc.IntegrityError):
            _insert_source(upgrade_db, user_id, second, kind="unknown")
        with pytest.raises(sa.exc.IntegrityError):
            _insert_source(upgrade_db, user_id, third, kind="unknown", external_id="1")
        with pytest.raises(sa.exc.IntegrityError):
            _insert_source(upgrade_db, user_id, first, kind="garmin")
        _insert_source(upgrade_db, user_id, first, kind="strava", external_id="1", precedence=0)


class TestTheDowngrade:
    def test_it_deletes_the_unknown_sources_and_restores_the_one_identity_rule(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
        user_id = _insert_user(upgrade_db)
        plain = _insert_activity(upgrade_db, user_id)
        recorded = _insert_activity(upgrade_db, user_id)
        _insert_source(upgrade_db, user_id, recorded, kind="strava", external_id="3", precedence=0)
        alembic_chain.upgrade(upgrade_db, _REVISION)

        alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

        sources = _sources(upgrade_db)
        assert plain not in sources
        assert [source[0] for source in sources[recorded]] == ["strava"]
        assert "uq_activity_sources_unknown" not in {
            index["name"] for index in sa.inspect(upgrade_db).get_indexes("activity_sources")
        }
        with pytest.raises(sa.exc.IntegrityError):
            _insert_source(upgrade_db, user_id, plain, kind="unknown")


def test_a_bulk_imported_activity_without_a_key_keeps_its_import_record_on_its_source(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    user_id = _insert_user(upgrade_db)
    imported = _insert_activity(upgrade_db, user_id)
    plain = _insert_activity(upgrade_db, user_id)
    with upgrade_db.begin() as connection:
        connection.execute(
            sa.text("UPDATE activities SET import_info = CAST(:info AS json) WHERE id = :id"),
            {"info": '{"imported": true}', "id": imported},
        )

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        channels = dict(connection.execute(sa.text("SELECT activity_id, channel FROM activity_sources")).all())
    assert channels == {imported: "bulk_import", plain: None}
