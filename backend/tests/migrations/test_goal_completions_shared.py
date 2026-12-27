"""The goal-completions revision adds a privacy setting that is off for the accounts there are."""

import uuid

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "fe77da164f5d"
_REVISION = "4c9a7e2f5b81"


def _has_the_setting(upgrade_db) -> bool:
    columns = sa.inspect(upgrade_db).get_columns("users_privacy_settings")
    return "goal_completions_shared" in {column["name"] for column in columns}


def _insert_user_with_settings(engine) -> None:
    """Store an account and its privacy settings, as stored before the setting existed."""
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
        columns = sa.inspect(connection).get_columns("users_privacy_settings")
        hidden = {column["name"]: False for column in columns if column["name"].startswith("hide_")}
        settings = sa.Table("users_privacy_settings", sa.MetaData(), autoload_with=connection)
        connection.execute(
            sa.insert(settings).values(id=uuid.uuid4(), user_id=user_id, default_activity_visibility="public", **hidden)
        )


def test_the_upgrade_leaves_the_goals_of_an_existing_account_to_its_owner(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user_with_settings(upgrade_db)
    assert not _has_the_setting(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        shared = connection.execute(sa.text("SELECT goal_completions_shared FROM users_privacy_settings"))
        assert shared.scalars().all() == [False]


def test_the_downgrade_drops_the_setting(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert not _has_the_setting(upgrade_db)
