"""Fixtures for the tests that need a real PostgreSQL database.

They check behaviour SQLite cannot reproduce: per-session connection isolation,
a failed flush poisoning the session until rollback, row locks and the unique
indexes the application leans on. They run when ``TEST_DATABASE_URL`` names a
disposable database and are skipped otherwise, so the default ``pytest`` run
needs no database.

    docker run -d --rm --name endurain-test-pg -e POSTGRES_USER=endurain \\
        -e POSTGRES_PASSWORD=test -e POSTGRES_DB=endurain_test -p 55432:5432 postgres:18
    TEST_DATABASE_URL=postgresql+psycopg://endurain:test@localhost:55432/endurain_test \\
        uv run pytest -m postgres
"""

import pytest

import module_registry
import modules.users.contributor_registry as users_contributor_registry
from tests._helpers import alembic_chain
from tests._helpers.db import (
    POSTGRES_TEST_URL_ENV,
    create_postgres_session_factory,
    drop_postgres_schema,
    postgres_test_url,
)


def pytest_collection_modifyitems(items):
    """Mark every test in this directory so ``-m postgres`` selects them."""
    for item in items:
        if "tests/postgres/" in str(item.fspath).replace("\\", "/"):
            item.add_marker(pytest.mark.postgres)


@pytest.fixture(autouse=True)
def _user_contributors():
    """Install the callbacks the users service reaches when it creates a user, as the entry points do."""
    module_registry.configure_user_contributors()
    yield
    users_contributor_registry.clear()


@pytest.fixture(autouse=True)
def security_generations() -> None:
    """Keep the real security-generation functions: these tests run against PostgreSQL."""


@pytest.fixture
def pg_factory():
    if postgres_test_url() is None:
        pytest.skip(f"{POSTGRES_TEST_URL_ENV} is not set")
    factory = create_postgres_session_factory()
    try:
        yield factory
    finally:
        drop_postgres_schema(factory)


@pytest.fixture
def upgrade_db():
    """Yield an engine on an empty database, for the tests that run the real Alembic chain.

    It drops the whole ``public`` schema before the test and again after it, so it must never run beside other
    Postgres tests: each holds the shared-resource lock from ``tests/conftest.py`` for its whole run, and the reset
    in teardown leaves an empty schema for the ``pg_factory`` tests that follow.
    """
    if postgres_test_url() is None:
        pytest.skip(f"{POSTGRES_TEST_URL_ENV} is not set")
    engine = alembic_chain.upgrade_engine()
    try:
        alembic_chain.reset_public_schema(engine)
        yield engine
    finally:
        try:
            alembic_chain.reset_public_schema(engine)
        finally:
            engine.dispose()
