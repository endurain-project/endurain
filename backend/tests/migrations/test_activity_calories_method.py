"""The calories-method revision marks the calories every activity has as recorded, and its downgrade drops estimates."""

import uuid

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "c04c1a80a2ee"
_REVISION = "5d2f8b7a1c64"
_USER = uuid.UUID("00000000-0000-0000-0000-000000000001")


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


def _insert_activity(engine, calories: int | None, method: int | None = None) -> uuid.UUID:
    activity_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activities (id, user_id, distance, activity_type, start_time, end_time, created_at, "
                "visibility, total_elapsed_time, total_timer_time, hide_start_time, hide_location, hide_map, hide_hr, "
                "hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, hide_laps, hide_workout_sets_steps, "
                "hide_gear, is_hidden, calories) VALUES (:id, :user_id, 0, 1, now(), now(), now(), 0, 0, 0, "
                "false, false, false, false, false, false, false, false, false, false, false, false, false, :calories)"
            ).bindparams(id=activity_id, user_id=_USER, calories=calories)
        )
        if method is not None:
            connection.execute(
                sa.text("UPDATE activities SET calories_method = :method WHERE id = :id").bindparams(
                    method=method, id=activity_id
                )
            )
    return activity_id


def _calories(engine, activity_id: uuid.UUID) -> tuple:
    with engine.connect() as connection:
        return tuple(
            connection.execute(
                sa.text("SELECT calories, calories_method FROM activities WHERE id = :id").bindparams(id=activity_id)
            ).one()
        )


def test_the_upgrade_marks_existing_calories_recorded_and_leaves_an_activity_without_any_with_no_method(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    with_calories = _insert_activity(upgrade_db, 512)
    without = _insert_activity(upgrade_db, None)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _calories(upgrade_db, with_calories) == (512, 1)
    assert _calories(upgrade_db, without) == (None, None)
    column = {column["name"]: column for column in sa.inspect(upgrade_db).get_columns("activities")}["calories_method"]
    assert column["nullable"] is True
    assert column["comment"]


def test_the_downgrade_drops_the_column_and_the_estimated_calories(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    _insert_user(upgrade_db)
    recorded = _insert_activity(upgrade_db, 512, method=1)
    estimated = _insert_activity(upgrade_db, 640, method=4)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    with upgrade_db.connect() as connection:
        rows = dict(connection.execute(sa.text("SELECT id, calories FROM activities")).all())
    assert rows == {recorded: 512, estimated: None}
    assert "calories_method" not in {column["name"] for column in sa.inspect(upgrade_db).get_columns("activities")}
