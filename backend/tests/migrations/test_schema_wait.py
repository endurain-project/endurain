"""The wait for a schema another process migrates, which the worker, the scheduler and a non-migrating API share."""

import threading
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import OperationalError

import migrations.startup as migrations_startup
from tests._helpers import alembic_chain
from tests._helpers import database as test_database

_APP_DIR = Path(__file__).resolve().parents[2] / "app"


@pytest.fixture
def in_app_dir(monkeypatch):
    """Run as the process does, from the application directory where ``alembic.ini`` lives."""
    monkeypatch.chdir(_APP_DIR)


def _set_version(committed_sessions, table: str, revision: str) -> None:
    with committed_sessions() as db:
        db.execute(sa.update(sa.table(table, sa.column("version_num"))).values(version_num=revision))
        db.commit()


@pytest.fixture
def application_schema_behind(committed_sessions):
    _set_version(committed_sessions, "alembic_version", alembic_chain.V0_22_HEAD)


@pytest.fixture
def substrate_schema_behind(committed_sessions):
    _set_version(committed_sessions, "jasil_alembic_version", "rev0001")


class _RepairingStop(threading.Event):
    """A stop event whose wait lets the migration finish, as time passing would."""

    def __init__(self, repair) -> None:
        super().__init__()
        self._repair = repair
        self.waits = 0

    def wait(self, timeout: float | None = None) -> bool:
        self.waits += 1
        self._repair()
        return super().wait(0)


class TestWaitForCurrentSchema:
    def test_returns_at_once_when_the_schema_is_current(self, committed_sessions, in_app_dir):
        stop = _RepairingStop(lambda: None)

        migrations_startup.wait_for_current_schema(stop)

        assert stop.waits == 0

    def test_waits_while_the_schema_is_behind_then_returns(
        self, committed_sessions, in_app_dir, application_schema_behind
    ):
        """A process started before the migration ends must not serve or claim jobs against the old schema."""
        head = alembic_chain.script_directory().get_current_head()
        stop = _RepairingStop(lambda: _set_version(committed_sessions, "alembic_version", head))

        migrations_startup.wait_for_current_schema(stop)

        assert stop.waits == 1
        assert not stop.is_set()

    def test_stops_waiting_when_told_to_stop(self, committed_sessions, in_app_dir, application_schema_behind):
        stop = threading.Event()
        stop.set()

        migrations_startup.wait_for_current_schema(stop)

    def test_a_database_that_cannot_be_reached_is_an_error(self, in_app_dir, monkeypatch):
        monkeypatch.setattr(migrations_startup, "engine", test_database.unreachable_engine())

        with pytest.raises(OperationalError):
            migrations_startup.wait_for_current_schema(threading.Event())


class TestSchemaIsCurrent:
    def test_true_when_both_schemas_are_current(self, committed_sessions, in_app_dir):
        assert migrations_startup.schema_is_current() is True

    def test_false_when_the_application_schema_is_behind(
        self, committed_sessions, in_app_dir, application_schema_behind
    ):
        assert migrations_startup.schema_is_current() is False

    def test_false_when_the_substrate_schema_is_behind(self, committed_sessions, in_app_dir, substrate_schema_behind):
        assert migrations_startup.schema_is_current() is False


class TestSchemaIsBehind:
    """What a running process asks: unlike the wait at startup, it accepts a schema a newer release migrated."""

    def test_false_when_both_schemas_are_current(self, committed_sessions, in_app_dir):
        assert migrations_startup.schema_is_behind() is False

    def test_true_when_the_application_schema_is_behind(
        self, committed_sessions, in_app_dir, application_schema_behind
    ):
        assert migrations_startup.schema_is_behind() is True

    def test_true_when_the_substrate_schema_is_behind(self, committed_sessions, in_app_dir, substrate_schema_behind):
        assert migrations_startup.schema_is_behind() is True

    @pytest.mark.parametrize("table", ["alembic_version", "jasil_alembic_version"])
    def test_false_when_a_newer_release_migrated_the_schema(self, committed_sessions, in_app_dir, table):
        _set_version(committed_sessions, table, "a-later-release")

        assert migrations_startup.schema_is_behind() is False

    def test_it_follows_the_database_from_one_call_to_the_next(self, committed_sessions, in_app_dir):
        head = alembic_chain.script_directory().get_current_head()
        answers = []
        for revision in (head, alembic_chain.V0_22_HEAD, head):
            _set_version(committed_sessions, "alembic_version", revision)
            answers.append(migrations_startup.schema_is_behind())

        assert answers == [False, True, False]

    def test_a_database_that_cannot_be_reached_is_an_error(self, in_app_dir, monkeypatch):
        monkeypatch.setattr(migrations_startup, "engine", test_database.unreachable_engine())

        with pytest.raises(OperationalError):
            migrations_startup.schema_is_behind()
