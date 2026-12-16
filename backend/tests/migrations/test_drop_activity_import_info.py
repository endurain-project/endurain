"""The revision that drops the activity import record, and its downgrade, which rebuilds it from the sources."""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "8b4f2c6e1d93"
_REVISION = "a47c3e9b1f62"
_SHA = "a" * 64
_FIRST = datetime(2026, 3, 1, 8, 30, 15, tzinfo=UTC)
_SECOND = datetime(2026, 4, 2, 9, 0, 0, tzinfo=UTC)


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


def _insert_activity(engine, user_id: uuid.UUID) -> uuid.UUID:
    activity_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activities (id, user_id, distance, activity_type, start_time, end_time, created_at, "
                "visibility, total_elapsed_time, total_timer_time, hide_start_time, hide_location, hide_map, hide_hr, "
                "hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, hide_laps, hide_workout_sets_steps, "
                "hide_gear, is_hidden) VALUES (:id, :user_id, 0, 1, now(), now(), now(), 0, 0, 0, false, false, false, "
                "false, false, false, false, false, false, false, false, false, false)"
            ),
            {"id": activity_id, "user_id": user_id},
        )
    return activity_id


def _insert_source(
    engine, user_id: uuid.UUID, activity_id: uuid.UUID, *, kind: str, channel: str | None, received_at: datetime, **ids
) -> None:
    identity = {"external_id": None, "file_sha256": None, **ids}
    precedence = 0 if kind == "strava" else 2
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activity_sources (id, activity_id, user_id, kind, external_id, file_sha256, precedence, "
                "channel, received_at) VALUES (gen_random_uuid(), :activity_id, :user_id, :kind, :external_id, "
                ":file_sha256, :precedence, :channel, :received_at)"
            ),
            {
                "activity_id": activity_id,
                "user_id": user_id,
                "kind": kind,
                "precedence": precedence,
                "channel": channel,
                "received_at": received_at,
                **identity,
            },
        )


def _import_info(engine) -> dict[uuid.UUID, dict | None]:
    with engine.connect() as connection:
        return {
            row.id: row.import_info for row in connection.execute(sa.text("SELECT id, import_info FROM activities"))
        }


def _columns(engine) -> set[str]:
    return {column["name"] for column in sa.inspect(engine).get_columns("activities")}


def test_the_upgrade_drops_the_column(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert "import_info" in _columns(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert "import_info" not in _columns(upgrade_db)


def test_the_downgrade_adds_a_nullable_json_column_and_fills_it_for_the_bulk_imported_activities(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    basic = _insert_activity(upgrade_db, user_id)
    _insert_source(
        upgrade_db, user_id, basic, kind="file", channel="bulk_import", received_at=_SECOND, file_sha256=_SHA
    )
    exported = _insert_activity(upgrade_db, user_id)
    _insert_source(
        upgrade_db, user_id, exported, kind="file", channel="bulk_import", received_at=_SECOND, file_sha256="b" * 64
    )
    _insert_source(
        upgrade_db, user_id, exported, kind="strava", channel="bulk_import", received_at=_FIRST, external_id="42"
    )
    uploaded = _insert_activity(upgrade_db, user_id)
    _insert_source(
        upgrade_db, user_id, uploaded, kind="file", channel="upload", received_at=_FIRST, file_sha256="c" * 64
    )
    synced = _insert_activity(upgrade_db, user_id)
    _insert_source(
        upgrade_db, user_id, synced, kind="strava", channel="strava_sync", received_at=_FIRST, external_id="7"
    )
    unknown = _insert_activity(upgrade_db, user_id)
    _insert_source(upgrade_db, user_id, unknown, kind="unknown", channel=None, received_at=_FIRST)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    column = next(
        column for column in sa.inspect(upgrade_db).get_columns("activities") if column["name"] == "import_info"
    )
    assert column["nullable"] is True
    assert isinstance(column["type"], sa.JSON)
    assert _import_info(upgrade_db) == {
        basic: {"imported": True, "import_source": "Basic bulk import", "import_ISO_time": "2026-04-02T09:00:00+00:00"},
        exported: {
            "imported": True,
            "import_source": "Strava bulk import",
            "import_ISO_time": "2026-03-01T08:30:15+00:00",
            "strava_activity_id": 42,
        },
        uploaded: None,
        synced: None,
        unknown: None,
    }


def test_the_downgrade_dates_the_record_by_the_earliest_bulk_import_source_and_ignores_a_strava_sync_source(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    activity = _insert_activity(upgrade_db, user_id)
    _insert_source(
        upgrade_db, user_id, activity, kind="file", channel="bulk_import", received_at=_SECOND, file_sha256=_SHA
    )
    _insert_source(
        upgrade_db, user_id, activity, kind="file", channel="bulk_import", received_at=_FIRST, file_sha256="d" * 64
    )
    _insert_source(
        upgrade_db, user_id, activity, kind="strava", channel="strava_sync", received_at=_FIRST, external_id="9"
    )

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _import_info(upgrade_db)[activity] == {
        "imported": True,
        "import_source": "Basic bulk import",
        "import_ISO_time": "2026-03-01T08:30:15+00:00",
    }


def test_the_downgrade_leaves_out_a_strava_id_that_is_not_a_number(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    activity = _insert_activity(upgrade_db, user_id)
    _insert_source(
        upgrade_db, user_id, activity, kind="file", channel="bulk_import", received_at=_SECOND, file_sha256=_SHA
    )
    _insert_source(
        upgrade_db, user_id, activity, kind="strava", channel="bulk_import", received_at=_FIRST, external_id="abc"
    )

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _import_info(upgrade_db)[activity] == {
        "imported": True,
        "import_source": "Basic bulk import",
        "import_ISO_time": "2026-03-01T08:30:15+00:00",
    }


def test_the_upgrade_after_the_downgrade_drops_the_column_again(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert "import_info" not in _columns(upgrade_db)
