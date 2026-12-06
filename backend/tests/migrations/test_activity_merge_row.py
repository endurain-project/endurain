"""The merge revision registers the merge data migration as pending, and its downgrade deletes the row."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "e6b3f9a1c4d7"
_REVISION = "c3d8f1a6b2e9"
_MERGE_MIGRATION_ID = 16


def _merge_row(engine) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            sa.text("SELECT name, executed FROM migrations WHERE id = :id"), {"id": _MERGE_MIGRATION_ID}
        )
        found = row.mappings().one_or_none()
    return dict(found) if found is not None else None


def test_the_upgrade_registers_the_merge_as_pending(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert _merge_row(upgrade_db) is None

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _merge_row(upgrade_db) == {"name": "v0.22.0", "executed": False}


def test_the_downgrade_deletes_the_merge_row(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _merge_row(upgrade_db) is None
