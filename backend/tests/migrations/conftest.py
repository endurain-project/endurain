"""Fixtures for the migration tests."""

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

import migrations.models as migrations_models
import migrations.upgrade_service as migrations_upgrade_service
from tests._helpers import database as test_database


@pytest.fixture
def upgrade_db(_worker_database) -> Iterator[Engine]:
    """Yield an engine on an empty database of this process's own, for the tests that run the real Alembic chain."""
    engine = test_database.create_chain_database()
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def upgrade_pending(request: pytest.FixtureRequest) -> None:
    """Set the walks that close the API pending, as on a database that held activities before v0.22.

    A freshly migrated database has no activities, so the upgrade registers those walks executed. The rows are
    written in the session the test uses: the rolled-back ``db`` when it asks for it, ``committed_sessions`` otherwise.
    """

    def set_pending(db: Session) -> None:
        for walk in migrations_upgrade_service.WALKS_CLOSING_THE_API:
            db.get(migrations_models.Migration, walk.migration_id).executed = False
        db.commit()

    if "db" in request.fixturenames:
        set_pending(request.getfixturevalue("db"))
    else:
        with request.getfixturevalue("committed_sessions")() as db:
            set_pending(db)
