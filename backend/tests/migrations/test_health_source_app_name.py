"""The app-name revision moves the name of an app off the user's label; the downgrade puts it back."""

import uuid

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "2f9b6d40e7c1"
_REVISION = "7a1c4e9d52b8"


def _rows(engine, *columns: str) -> set[tuple]:
    table = sa.Table("health_data_sources", sa.MetaData(), autoload_with=engine)
    with engine.connect() as connection:
        return {tuple(row) for row in connection.execute(sa.select(*(table.c[column] for column in columns)))}


def test_the_name_of_an_app_moves_and_the_one_of_an_api_key_stays(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    user_id = uuid.uuid4()
    with upgrade_db.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', 'ada', 'ada@example.com', 'us', true, false, true, 'female', 'regular', "
                "'monday', 'metric', 'euro')"
            ),
            {"id": user_id},
        )
        for app_id, name in (("com.example.app", "Example"), ("com.example.unnamed", None), (None, "Bridge")):
            connection.execute(
                sa.text(
                    "INSERT INTO health_data_sources (id, user_id, kind, app_id, name) "
                    "VALUES (:id, :user_id, 'client', :app_id, :name)"
                ),
                {"id": uuid.uuid4(), "user_id": user_id, "app_id": app_id, "name": name},
            )

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _rows(upgrade_db, "app_id", "name", "app_name", "version") == {
        ("com.example.app", None, "Example", 2),
        ("com.example.unnamed", None, None, 1),
        (None, "Bridge", None, 1),
    }

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _rows(upgrade_db, "app_id", "name") == {
        ("com.example.app", "Example"),
        ("com.example.unnamed", None),
        (None, "Bridge"),
    }
