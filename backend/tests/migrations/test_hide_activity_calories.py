"""The hide-calories revision adds the two flags, false for every existing row and without a default, and its
downgrade drops them."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "5d2f8b7a1c64"
_REVISION = "8e4a1d6c2f95"
_COLUMNS = (("activities", "hide_calories"), ("users_privacy_settings", "hide_activity_calories"))


def _column(engine, table: str, name: str) -> dict | None:
    return {column["name"]: column for column in sa.inspect(engine).get_columns(table)}.get(name)


def test_the_upgrade_adds_two_commented_not_null_flags_without_a_default(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    for table, name in _COLUMNS:
        column = _column(upgrade_db, table, name)
        assert column is not None
        assert column["nullable"] is False
        assert column["default"] is None
        assert column["comment"] == "Hide activity calories"


def test_existing_privacy_settings_keep_calories_visible(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    with upgrade_db.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES ('00000000-0000-0000-0000-000000000001', 'Ada', 'ada', 'ada@example.com', 'us', true, false, "
                "true, 'female', 'regular', 'monday', 'metric', 'euro')"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO users_privacy_settings (id, user_id, default_activity_visibility, "
                "hide_activity_start_time, hide_activity_location, hide_activity_map, hide_activity_hr, "
                "hide_activity_power, "
                "hide_activity_cadence, hide_activity_elevation, hide_activity_speed, hide_activity_pace, "
                "hide_activity_laps, hide_activity_workout_sets_steps, hide_activity_gear) VALUES "
                "(gen_random_uuid(), '00000000-0000-0000-0000-000000000001', 2, false, false, false, false, false, "
                "false, false, false, false, false, false, false)"
            )
        )

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        assert (
            connection.execute(sa.text("SELECT hide_activity_calories FROM users_privacy_settings")).scalar_one()
            is False
        )


def test_the_downgrade_drops_the_flags(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    for table, name in _COLUMNS:
        assert _column(upgrade_db, table, name) is None
