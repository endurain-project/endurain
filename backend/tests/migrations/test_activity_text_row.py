"""The activity text revision registers the data migration that gives escaped text its characters back."""

import uuid

import pytest
import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "8b3d6f0a2c51"
_REVISION = "2f9b7e4c6d18"
_ACTIVITY_TEXT_MIGRATION_ID = 27


def _activity_text_row(engine) -> dict | None:
    with engine.connect() as connection:
        found = (
            connection.execute(
                sa.text("SELECT name, executed FROM migrations WHERE id = :id"), {"id": _ACTIVITY_TEXT_MIGRATION_ID}
            )
            .mappings()
            .one_or_none()
        )
    return dict(found) if found is not None else None


def _add_activity(engine, description: str | None = None, private_notes: str | None = None) -> None:
    """Store one user and one activity of theirs with the text given."""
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
        connection.execute(
            sa.text(
                "INSERT INTO activities (id, user_id, distance, activity_type, start_time, end_time, created_at, "
                "visibility, total_elapsed_time, total_timer_time, hide_start_time, hide_location, hide_map, hide_hr, "
                "hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, hide_laps, hide_workout_sets_steps, "
                "hide_gear, hide_calories, is_hidden, description, private_notes) VALUES (:id, :user_id, 0, 1, now(), "
                "now(), now(), 0, 0, 0, false, false, false, false, false, false, false, false, false, false, false, "
                "false, false, false, :description, :private_notes)"
            ),
            {"id": uuid.uuid4(), "user_id": user_id, "description": description, "private_notes": private_notes},
        )


@pytest.mark.parametrize("text", [{"description": "a -&gt; b"}, {"private_notes": "R&amp;D"}])
def test_the_upgrade_registers_the_migration_as_pending_when_a_text_is_escaped(upgrade_db, text):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _add_activity(upgrade_db, **text)
    assert _activity_text_row(upgrade_db) is None

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _activity_text_row(upgrade_db) == {"name": "v0.23.0", "executed": False}
    assert alembic_chain.schema_differences(upgrade_db) == []


def test_the_upgrade_registers_the_migration_executed_when_no_text_is_escaped(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _add_activity(upgrade_db, description="plain & simple")

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _activity_text_row(upgrade_db) == {"name": "v0.23.0", "executed": True}


def test_the_downgrade_deletes_the_migration_row(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _activity_text_row(upgrade_db) is None
