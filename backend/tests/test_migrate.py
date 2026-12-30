"""The ``APP_ROLE=migrate`` entry point: what it leaves in the database, what it logs and how it fails.

Its exit status, which a pipeline reads, is checked on the real process in ``tests/distributed``.
"""

import threading
from pathlib import Path

import jasil.migrations as jasil_migrations
import jasil.runtime as platform_runtime
import jasil.testing as jasil_testing
import pytest
import sqlalchemy as sa
from sqlalchemy.exc import OperationalError

import core.config as core_config
import core.database as core_database
import core.scheduler as core_scheduler
import migrate
import migrations.startup as migrations_startup
import migrations.utils as migrations_utils
import modules.users.contributor_registry as users_contributor_registry
from tests._factories.migrations import make_migration
from tests._helpers import alembic_chain
from tests._helpers import database as test_database

_APP_DIR = Path(__file__).resolve().parents[1] / "app"
_MIGRATED = "Database migrated"


def _forget_registrations() -> None:
    jasil_testing.reset_all()
    users_contributor_registry.clear()


@pytest.fixture(autouse=True)
def fresh_process(committed_sessions, monkeypatch):
    """A process that registered nothing yet, in the application directory, with the settings of a real one."""
    monkeypatch.chdir(_APP_DIR)
    monkeypatch.setattr(core_config, "check_environment", lambda: None)
    monkeypatch.setattr(migrate.core_logger, "setup_main_logger", lambda: None)
    _forget_registrations()


@pytest.fixture
def empty_database(committed_sessions):
    """The process's database with nothing in it, as a first deployment finds it."""
    with core_database.engine.begin() as connection:
        connection.execute(sa.text("DROP SCHEMA public CASCADE"))
        connection.execute(sa.text("CREATE SCHEMA public"))


def _catalog_size() -> int:
    with core_database.engine.connect() as connection:
        return connection.execute(sa.text("SELECT count(*) FROM jasil_audit_actions")).scalar_one()


def _outcome(app_log):
    (record,) = [record for record in app_log.records if record.getMessage() == _MIGRATED]
    return record


def test_an_empty_database_is_brought_to_the_current_schema_with_its_audit_catalog(empty_database, app_log):
    assert not migrations_startup.schema_is_current()

    migrate.main()

    assert migrations_startup.schema_is_current()
    assert _catalog_size() > 0
    outcome = _outcome(app_log)
    assert not hasattr(outcome, "schema_before"), "a new database is at no revision"
    assert outcome.schema_after == alembic_chain.script_directory().get_current_head()
    assert not hasattr(outcome, "platform_schema_before")
    assert outcome.platform_schema_after == jasil_migrations.head_revision()
    assert outcome.audit_actions_added == _catalog_size()


def test_a_current_database_is_left_as_it_is_and_a_second_run_changes_nothing(app_log):
    migrate.main()
    catalog = _catalog_size()
    app_log.clear()
    _forget_registrations()

    migrate.main()

    outcome = _outcome(app_log)
    assert outcome.schema_before == outcome.schema_after
    assert outcome.platform_schema_before == outcome.platform_schema_after
    assert outcome.audit_actions_added == 0
    assert _catalog_size() == catalog


def test_a_failing_migration_is_logged_and_ends_the_process_with_the_error(committed_sessions, monkeypatch, app_log):
    with committed_sessions() as db:
        make_migration(db, 41)
        db.commit()

    def fail(_db) -> None:
        raise RuntimeError("boom")

    monkeypatch.setitem(migrations_utils._SYNC_MIGRATIONS, 41, fail)

    with pytest.raises(RuntimeError, match="boom"):
        migrate.main()

    assert _MIGRATED not in app_log.text
    (failure,) = [record for record in app_log.records if record.getMessage() == "Database migration failed"]
    assert failure.levelname == "ERROR"
    assert "boom" in str(failure.exc_info[1])


def test_a_database_that_cannot_be_reached_ends_the_process_with_the_error(monkeypatch, app_log):
    unreachable = test_database.unreachable_engine()
    monkeypatch.setattr(core_database, "engine", unreachable)
    monkeypatch.setattr(migrations_startup, "engine", unreachable)

    with pytest.raises(OperationalError):
        migrate.main()

    assert "Database migration failed" in app_log.text


def test_it_starts_no_scheduler_or_worker_and_releases_the_platform():
    before = {thread.name for thread in threading.enumerate()}

    migrate.main()

    assert not core_scheduler.scheduler.running
    assert not platform_runtime.is_platform_active()
    assert "durable-job-worker" not in {thread.name for thread in threading.enumerate()} - before
