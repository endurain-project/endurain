"""The is_hidden comment revision names the owner's choice, and its downgrade restores the duplicate-review comment."""

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "6a1d9c4e7b25"
_REVISION = "2b7e5f0c9d31"
_PREVIOUS_COMMENT = "Indicates if the activity is hidden (e.g., duplicate activity waiting to be reviewed by the user)"
_COMMENT = "Whether the owner hides the activity from everyone else"


def _comment(engine) -> str | None:
    columns = {column["name"]: column for column in sa.inspect(engine).get_columns("activities")}
    return columns["is_hidden"]["comment"]


def test_the_upgrade_comments_is_hidden_as_the_owners_choice(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert _comment(upgrade_db) == _PREVIOUS_COMMENT

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _comment(upgrade_db) == _COMMENT


def test_the_downgrade_restores_the_duplicate_review_comment(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _comment(upgrade_db) == _PREVIOUS_COMMENT
