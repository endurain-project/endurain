"""The training load settings revision gives every existing user an empty settings row; its downgrade drops the
table."""

import uuid

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "b1f7c3a9d5e2"
_REVISION = "c4e8a1f6b370"


def _insert_user(engine, username: str) -> uuid.UUID:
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
    return user_id


def test_the_upgrade_gives_every_existing_user_an_empty_row_at_the_first_version(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    users = {_insert_user(upgrade_db, "ada"), _insert_user(upgrade_db, "bob")}

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        rows = connection.execute(
            sa.text("SELECT user_id, heart_rate_first_sports, version FROM training_load_settings")
        ).all()
    assert sorted(tuple(row) for row in rows) == sorted((user_id, [], 1) for user_id in users)


def test_the_downgrade_drops_the_table(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db, "ada")
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert "training_load_settings" not in sa.inspect(upgrade_db).get_table_names()
