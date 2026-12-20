"""The cursor comment revision names both resume points, and its downgrade restores the bulk-import-only comment."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "277505822c77"
_REVISION = "eb8a53629ad5"
_PREVIOUS_COMMENT = "Last archive member a bulk import handled; the next batch resumes after it"
_COMMENT = (
    "Where the job resumes: the last archive member a bulk import handled, or the ISO datetime "
    "the next chunk of a refresh's window starts at"
)


def _comment(engine) -> str | None:
    columns = {column["name"]: column for column in sa.inspect(engine).get_columns("activity_ingestion_jobs")}
    return columns["cursor"]["comment"]


def test_the_upgrade_comments_cursor_as_the_resume_point_of_both_kinds(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert _comment(upgrade_db) == _PREVIOUS_COMMENT

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _comment(upgrade_db) == _COMMENT


def test_the_downgrade_restores_the_bulk_import_comment(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _comment(upgrade_db) == _PREVIOUS_COMMENT
