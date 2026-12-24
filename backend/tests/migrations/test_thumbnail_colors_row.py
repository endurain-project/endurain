"""The thumbnail sport colours revision registers the data migration that draws the stored thumbnails again.

The migration is registered pending when an activity has a thumbnail, and executed on a database without any; the
downgrade deletes the row.
"""

import uuid

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "565e01f0f74e"
_REVISION = "ec063b789c97"
_THUMBNAIL_COLORS_MIGRATION_ID = 20


def _thumbnail_colors_row(engine) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            sa.text("SELECT name, executed FROM migrations WHERE id = :id"), {"id": _THUMBNAIL_COLORS_MIGRATION_ID}
        )
        found = row.mappings().one_or_none()
    return dict(found) if found is not None else None


def _insert_activity(engine, *, thumbnail: str | None) -> None:
    """Store one activity, with a map thumbnail when ``thumbnail`` is given."""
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
                "hide_gear, hide_calories, is_hidden, map_thumbnail_path) VALUES (:id, :user_id, 0, 1, now(), now(), "
                "now(), 0, 0, 0, false, false, false, false, false, false, false, false, false, false, false, false, "
                "false, false, :thumbnail)"
            ),
            {"id": activity_id, "user_id": user_id, "thumbnail": thumbnail},
        )


def test_the_upgrade_registers_the_migration_as_pending_on_a_database_with_a_thumbnail(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_activity(upgrade_db, thumbnail="activity.webp")
    assert _thumbnail_colors_row(upgrade_db) is None

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _thumbnail_colors_row(upgrade_db) == {"name": "v2027.1.0", "executed": False}


def test_the_upgrade_registers_the_migration_executed_on_a_database_without_a_thumbnail(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_activity(upgrade_db, thumbnail=None)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _thumbnail_colors_row(upgrade_db) == {"name": "v2027.1.0", "executed": True}


def test_the_downgrade_deletes_the_migration_row(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _thumbnail_colors_row(upgrade_db) is None
