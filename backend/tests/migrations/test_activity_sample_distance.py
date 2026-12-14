"""The sample distance revision adds the ``distance`` channel to ``activity_samples``, compressed and as long as the
timeline, and its downgrade drops it."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "8e4a1d6c2f95"
_REVISION = "f2a6c9d41b37"


def _column(engine) -> dict | None:
    return {column["name"]: column for column in sa.inspect(engine).get_columns("activity_samples")}.get("distance")


def _constraints(engine) -> set[str]:
    return {constraint["name"] for constraint in sa.inspect(engine).get_check_constraints("activity_samples")}


def test_the_upgrade_adds_a_nullable_commented_lz4_array_as_long_as_the_timeline(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert _column(upgrade_db) is None

    alembic_chain.upgrade(upgrade_db, _REVISION)

    column = _column(upgrade_db)
    assert column is not None
    assert column["nullable"] is True
    assert column["comment"] == (
        "Distance from the activity start per sample, in meters; NULL when the activity covers none"
    )
    assert "ck_activity_samples_distance_len" in _constraints(upgrade_db)
    with upgrade_db.connect() as connection:
        compression = connection.execute(
            sa.text(
                "SELECT attcompression FROM pg_attribute WHERE attrelid = 'activity_samples'::regclass "
                "AND attname = 'distance'"
            )
        ).scalar_one()
    assert compression == "l"


def test_the_downgrade_drops_the_channel(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _column(upgrade_db) is None
    assert "ck_activity_samples_distance_len" not in _constraints(upgrade_db)
