"""The exercise-titles revision drops the global table and its downgrade recreates it empty, as the baseline had it."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "5a3c8e1f7d24"
_REVISION = "d1e7a39f5c80"
_TABLE = "activity_exercise_titles"


def test_the_upgrade_drops_the_table(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert sa.inspect(upgrade_db).has_table(_TABLE)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert not sa.inspect(upgrade_db).has_table(_TABLE)


def test_the_downgrade_recreates_the_empty_table_with_the_baseline_shape(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    baseline = sa.inspect(upgrade_db)
    expected = {
        "columns": {(c["name"], c["nullable"], c["comment"]) for c in baseline.get_columns(_TABLE)},
        "unique": {(u["name"], tuple(u["column_names"])) for u in baseline.get_unique_constraints(_TABLE)},
        "pk": baseline.get_pk_constraint(_TABLE)["constrained_columns"],
    }
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    restored = sa.inspect(upgrade_db)
    assert {(c["name"], c["nullable"], c["comment"]) for c in restored.get_columns(_TABLE)} == expected["columns"]
    unique = {(u["name"], tuple(u["column_names"])) for u in restored.get_unique_constraints(_TABLE)}
    assert unique == expected["unique"]
    assert restored.get_pk_constraint(_TABLE)["constrained_columns"] == expected["pk"]
    with upgrade_db.connect() as connection:
        assert connection.scalar(sa.text("SELECT count(*) FROM activity_exercise_titles")) == 0
