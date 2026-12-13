"""The heatmap track revision adds the table and registers the backfill, and its downgrade removes both.

The backfill is registered pending when samples with positions are stored, and executed on a database without any.
"""

import uuid

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "4dd2f2f9eaa0"
_REVISION = "9afd65316723"
_BACKFILL_MIGRATION_ID = 18


def _backfill_row(engine) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            sa.text("SELECT name, executed FROM migrations WHERE id = :id"), {"id": _BACKFILL_MIGRATION_ID}
        )
        found = row.mappings().one_or_none()
    return dict(found) if found is not None else None


def _insert_samples(engine, *, positioned: bool) -> None:
    user_id = uuid.uuid4()
    activity_id = uuid.uuid4()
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
        connection.execute(
            sa.text(
                "INSERT INTO activities (id, user_id, distance, activity_type, start_time, end_time, created_at, "
                "visibility, total_elapsed_time, total_timer_time, hide_start_time, hide_location, hide_map, hide_hr, "
                "hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, hide_laps, hide_workout_sets_steps, "
                "hide_gear, is_hidden) VALUES (:id, :user_id, 0, 1, now(), now(), now(), 0, 0, 0, "
                "false, false, false, false, false, false, false, false, false, false, false, false, false)"
            ),
            {"id": activity_id, "user_id": user_id},
        )
        connection.execute(
            sa.text(
                "INSERT INTO activity_samples (activity_id, offsets_ms, latitude, longitude, heart_rate) "
                "VALUES (:id, ARRAY[0, 1000], CAST(:latitude AS double precision[]), "
                "CAST(:longitude AS double precision[]), ARRAY[100.0, 101.0]::real[])"
            ),
            {
                "id": activity_id,
                "latitude": [45.0, 45.001] if positioned else None,
                "longitude": [7.0, 7.0] if positioned else None,
            },
        )


def test_the_upgrade_registers_the_backfill_as_pending_when_samples_have_positions(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_samples(upgrade_db, positioned=True)
    assert _backfill_row(upgrade_db) is None

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _backfill_row(upgrade_db) == {"name": "v0.22.0", "executed": False}


def test_the_upgrade_registers_the_backfill_executed_when_no_samples_have_positions(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_samples(upgrade_db, positioned=False)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _backfill_row(upgrade_db) == {"name": "v0.22.0", "executed": True}


def test_the_downgrade_drops_the_table_and_deletes_the_backfill_row(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _backfill_row(upgrade_db) is None
    assert "activity_heatmap_tracks" not in sa.inspect(upgrade_db).get_table_names()
