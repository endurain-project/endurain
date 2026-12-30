"""The lengths revision registers the data migration that reads the pool lengths of the stored lap swims.

The migration is registered pending when a lap swim or a multisport activity keeps its file, and executed otherwise.
"""

import uuid

import pytest
import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "4e7a2c9f1d63"
_REVISION = "8c2f6a1e5b94"
_LENGTHS_MIGRATION_ID = 31


def _row(engine) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            sa.text("SELECT name, executed FROM migrations WHERE id = :id"), {"id": _LENGTHS_MIGRATION_ID}
        )
        found = row.mappings().one_or_none()
    return dict(found) if found is not None else None


def _insert_activity(engine, activity_type: int, *, with_file: bool) -> None:
    """Store one activity, as it was before the lengths revision."""
    user_id = uuid.uuid4()
    activity_id = uuid.uuid4()
    file_id = uuid.uuid4()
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
                "hide_gear, hide_calories, is_hidden) VALUES (:id, :user_id, 0, :type, now(), now(), now(), 0, 0, 0, "
                "false, false, false, false, false, false, false, false, false, false, false, false, false, false)"
            ),
            {"id": activity_id, "user_id": user_id, "type": activity_type},
        )
        if with_file:
            connection.execute(
                sa.text(
                    "INSERT INTO activity_files (id, user_id, sha256, storage_key, extension, size_bytes, state) "
                    "VALUES (:id, :user_id, :sha256, 'files/swim.fit', '.fit', 1, 'attached')"
                ),
                {"id": file_id, "user_id": user_id, "sha256": "a" * 64},
            )
            connection.execute(
                sa.text("UPDATE activities SET file_id = :file_id WHERE id = :id"),
                {"file_id": file_id, "id": activity_id},
            )


@pytest.mark.parametrize(
    ("activity_type", "with_file", "executed"),
    [(8, True, False), (48, True, False), (8, False, True), (1, True, True), (None, False, True)],
    ids=["swim", "multisport", "swim without a file", "run", "no activity"],
)
def test_the_upgrade_registers_the_migration_pending_only_where_it_has_work(
    upgrade_db, activity_type, with_file, executed
):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    if activity_type is not None:
        _insert_activity(upgrade_db, activity_type, with_file=with_file)
    assert _row(upgrade_db) is None

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _row(upgrade_db) == {"name": "v2027.1.0", "executed": executed}


def test_the_downgrade_deletes_the_row_the_table_and_the_columns(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _row(upgrade_db) is None
    inspector = sa.inspect(upgrade_db)
    assert "activity_lengths" not in inspector.get_table_names()
    assert not {"pool_length", "pool_length_unit", "length_count", "swim_stroke"} & {
        column["name"] for column in inspector.get_columns("activities")
    }
