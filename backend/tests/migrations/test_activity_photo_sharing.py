"""The photo-sharing revision hides the photos stored before it and leaves a new account to the server's default."""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "8c2f6a1e5b94"
_REVISION = "a3d94f7c1b28"
_START = datetime(2026, 3, 10, 8, tzinfo=UTC)
_USER = uuid.UUID("11111111-1111-4111-8111-111111111111")


def _insert_account(engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', 'ada', 'ada@example.com', 'us', true, false, true, 'female', 'regular', "
                "'monday', 'metric', 'euro')"
            ),
            {"id": _USER},
        )
        connection.execute(
            sa.text(
                "INSERT INTO activities (id, user_id, distance, activity_type, start_time, end_time, created_at, "
                "updated_at, visibility, total_elapsed_time, total_timer_time, hide_start_time, hide_location, "
                "hide_map, hide_hr, hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, hide_laps, "
                "hide_workout_sets_steps, hide_gear, hide_calories, is_hidden) VALUES (:id, :user_id, 0, 1, :start, "
                ":start, :start, :start, 0, 0, 0, false, false, false, false, false, false, false, false, false, "
                "false, false, false, false, false)"
            ),
            {"id": uuid.uuid4(), "user_id": _USER, "start": _START},
        )
        settings = sa.Table("users_privacy_settings", sa.MetaData(), autoload_with=connection)
        switches = {column.name: False for column in settings.columns if isinstance(column.type, sa.Boolean)}
        connection.execute(
            settings.insert().values(
                id=uuid.uuid4(), user_id=_USER, version=1, default_activity_visibility="public", **switches
            )
        )


def _value(engine, statement: str):
    with engine.connect() as connection:
        return connection.execute(sa.text(statement)).scalar_one()


def _default(engine, table: str, name: str):
    return next(c for c in sa.inspect(engine).get_columns(table) if c["name"] == name)["default"]


def test_the_photos_of_the_activities_and_accounts_there_are_start_hidden(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_account(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _value(upgrade_db, "SELECT hide_photos FROM activities") is True
    assert _value(upgrade_db, "SELECT hide_activity_photos FROM users_privacy_settings") is True
    assert _value(upgrade_db, "SELECT default_hide_activity_photos FROM server_settings") is False


def test_no_later_row_takes_the_value_the_stored_ones_got(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _default(upgrade_db, "activities", "hide_photos") is None
    assert _default(upgrade_db, "users_privacy_settings", "hide_activity_photos") is None


def test_the_downgrade_drops_every_column(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    added = {"hide_photos", "hide_activity_photos", "default_hide_activity_photos", "latitude", "longitude", "taken_at"}
    for table in ("activities", "users_privacy_settings", "server_settings", "activity_media"):
        assert not added & {column["name"] for column in sa.inspect(upgrade_db).get_columns(table)}
