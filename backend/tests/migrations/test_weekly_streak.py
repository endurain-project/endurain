"""The weekly streak revision gives every existing user the default settings and adds the sharing switch, off."""

import uuid

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "a3d94f7c1b28"
_REVISION = "5b7e2d9c4a16"
_SWITCH_REVISION = "9e4c1a7f3d52"


def _insert_user(engine, username: str) -> uuid.UUID:
    """Store an account and its privacy settings, as stored before the streak existed."""
    user_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', :username, :email, 'us', true, false, true, 'female', 'regular', "
                "'monday', 'metric', 'euro')"
            ).bindparams(id=user_id, username=username, email=f"{username}@example.com")
        )
        columns = sa.inspect(connection).get_columns("users_privacy_settings")
        hidden = {column["name"]: False for column in columns if column["name"].startswith("hide_")}
        settings = sa.Table("users_privacy_settings", sa.MetaData(), autoload_with=connection)
        connection.execute(
            sa.insert(settings).values(id=uuid.uuid4(), user_id=user_id, default_activity_visibility="public", **hidden)
        )
    return user_id


def _columns(engine, table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(engine).get_columns(table)}


def test_the_upgrade_gives_every_existing_user_the_default_settings_and_shares_nobodys_streak(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    users = {_insert_user(upgrade_db, "ada"), _insert_user(upgrade_db, "bob")}

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        rows = connection.execute(
            sa.text("SELECT user_id, target_unit, min_per_week, activity_types, version FROM users_streak_settings")
        ).all()
        shared = connection.execute(sa.text("SELECT streak_shared FROM users_privacy_settings")).scalars().all()
        default = connection.execute(sa.text("SELECT default_streak_shared FROM server_settings")).scalars().all()
    assert sorted(tuple(row) for row in rows) == sorted((user_id, "days", 1, [], 1) for user_id in users)
    assert shared == [False, False]
    assert default == [False]


def test_the_downgrade_drops_the_table_and_the_switches(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db, "ada")
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert "users_streak_settings" not in sa.inspect(upgrade_db).get_table_names()
    assert "streak_shared" not in _columns(upgrade_db, "users_privacy_settings")
    assert "default_streak_shared" not in _columns(upgrade_db, "server_settings")


def test_the_switch_is_off_for_every_existing_user_and_the_downgrade_drops_it(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db, "ada")

    alembic_chain.upgrade(upgrade_db, _SWITCH_REVISION)

    with upgrade_db.connect() as connection:
        assert connection.execute(sa.text("SELECT enabled FROM users_streak_settings")).scalars().all() == [False]

    alembic_chain.downgrade(upgrade_db, _REVISION)
    assert "enabled" not in _columns(upgrade_db, "users_streak_settings")
