"""The workout-step-name revision adds the nullable, commented name column and its downgrade drops it."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "7e2b4d9a1c56"
_REVISION = "5a3c8e1f7d24"


def test_the_upgrade_adds_the_commented_nullable_name_column(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert "name" not in {column["name"] for column in sa.inspect(upgrade_db).get_columns("activity_workout_steps")}

    alembic_chain.upgrade(upgrade_db, _REVISION)

    columns = {column["name"]: column for column in sa.inspect(upgrade_db).get_columns("activity_workout_steps")}
    assert columns["name"]["nullable"] is True
    assert columns["name"]["type"].length == 250
    assert columns["name"]["comment"]


def test_the_downgrade_drops_the_column(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert "name" not in {column["name"] for column in sa.inspect(upgrade_db).get_columns("activity_workout_steps")}
