"""The standalone durable-job worker entrypoint: its refusal to start and its stop while it waits for the schema.

Draining jobs in a worker process needs Redis and a second process, which ``tests/distributed`` runs for real.
"""

import threading
from pathlib import Path

import jasil.runtime as jasil_runtime
import pytest
import sqlalchemy as sa

import core.config as core_config
import worker
from tests._helpers import alembic_chain

_APP_DIR = Path(__file__).resolve().parents[1] / "app"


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


class TestRunWorkerProcess:
    def test_refuses_to_start_when_jobs_are_disabled(self, monkeypatch):
        """A worker without the durable queue is a misconfiguration; exiting 0 would hide it behind restarts."""
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        before = jasil_runtime.get_active_platform()

        with pytest.raises(OSError, match="JOBS_ENABLED"):
            worker.run_worker_process(stop=threading.Event())

        assert jasil_runtime.get_active_platform() is before

    def test_stops_without_building_a_platform_when_told_to_stop_while_the_schema_is_behind(
        self, committed_sessions, in_app_dir, application_schema_behind, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
        before = jasil_runtime.get_active_platform()
        stop = threading.Event()
        stop.set()

        worker.run_worker_process(stop=stop)

        assert jasil_runtime.get_active_platform() is before
