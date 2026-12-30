"""The probes of the API: ``/health/live`` answers for the process, ``/health/ready`` for what it needs."""

from pathlib import Path

import pytest
import sqlalchemy as sa

import core.config as core_config
import core.rate_limit as core_rate_limit
import migrations.startup as migrations_startup
from tests._helpers import alembic_chain
from tests._helpers import database as test_database

_APP_DIR = Path(__file__).resolve().parents[1] / "app"
_LIVE = f"{core_config.ROOT_PATH}/health/live"
_READY = f"{core_config.ROOT_PATH}/health/ready"


@pytest.fixture(autouse=True)
def in_app_dir(monkeypatch):
    """Run as the process does, from the application directory where ``alembic.ini`` lives."""
    monkeypatch.chdir(_APP_DIR)


@pytest.fixture
def stopping(app):
    app.state.stopping.set()
    yield
    app.state.stopping.clear()


def _set_application_revision(committed_sessions, revision: str) -> None:
    with committed_sessions() as db:
        db.execute(sa.update(sa.table("alembic_version", sa.column("version_num"))).values(version_num=revision))
        db.commit()


def _assert_not_ready(response, detail: str) -> None:
    assert response.status_code == 503
    assert response.headers["Content-Type"].startswith("application/problem+json")
    assert response.headers["Retry-After"] == "5"
    assert response.json()["detail"] == detail


class TestLive:
    def test_it_answers_without_the_database(self, client, monkeypatch):
        monkeypatch.setattr(migrations_startup, "engine", test_database.unreachable_engine())

        response = client.get(_LIVE)

        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    def test_it_answers_while_the_process_shuts_down(self, client, stopping):
        assert client.get(_LIVE).status_code == 200


class TestReady:
    def test_it_answers_when_the_database_answers_and_the_schema_is_current(self, client, committed_sessions):
        response = client.get(_READY)

        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    def test_it_is_503_while_the_process_shuts_down(self, client, committed_sessions, stopping):
        _assert_not_ready(client.get(_READY), "The process is shutting down")

    def test_it_is_503_when_the_database_does_not_answer(self, client, monkeypatch):
        monkeypatch.setattr(migrations_startup, "engine", test_database.unreachable_engine())

        _assert_not_ready(client.get(_READY), "Database unavailable")

    def test_it_is_503_when_the_schema_is_behind(self, client, committed_sessions):
        _set_application_revision(committed_sessions, alembic_chain.V0_22_HEAD)

        _assert_not_ready(client.get(_READY), "The database schema is older than this release")

    def test_a_replica_of_the_previous_release_stays_ready_once_the_schema_is_migrated(
        self, client, committed_sessions
    ):
        """The migration step runs before a rollout, so the replicas still to be replaced meet a newer schema."""
        _set_application_revision(committed_sessions, "a-later-release")

        assert client.get(_READY).status_code == 200


@pytest.mark.parametrize("path", [_LIVE, _READY])
def test_a_probe_is_never_rate_limited(client, committed_sessions, monkeypatch, path):
    """A probe refused with 429, or held up by the limiter's store, would take a healthy replica out."""
    monkeypatch.setattr(core_rate_limit.limiter, "enabled", True)

    def unreachable(*_args, **_kwargs):
        raise AssertionError("the limiter was asked")

    monkeypatch.setattr(core_rate_limit, "sync_check_limits", unreachable)

    assert client.get(path).status_code == 200
