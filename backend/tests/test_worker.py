"""The standalone durable-job worker entrypoint: its refusal to start and its stop while it waits for the schema.

Draining jobs in a worker process needs Redis and a second process, which ``tests/distributed`` runs for real.
"""

import threading
from pathlib import Path
from types import SimpleNamespace

import jasil.jobs.service as jobs_service
import jasil.runtime as jasil_runtime
import jasil.testing as jasil_testing
import pytest
import sqlalchemy as sa

import core.config as core_config
import modules.users.contributor_registry as users_contributor_registry
import probes as health_probes
import worker
from tests._helpers import alembic_chain
from tests._helpers import probes as probe_client

_APP_DIR = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture(autouse=True)
def health_port(monkeypatch) -> int:
    """A free port for the probes, so that workers of parallel tests do not collide."""
    port = probe_client.free_port()
    monkeypatch.setattr(core_config.settings, "HEALTH_PORT", port)
    return port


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

    def test_its_probes_follow_the_job_loop(self, committed_sessions, in_app_dir, health_port, monkeypatch):
        """The loop ticks before each job; one that stays silent longer than a job may run is stuck."""
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
        # The harness has no Redis: this one process keeps the state it would share.
        monkeypatch.setattr(core_config.settings, "ENVIRONMENT", "development")
        jasil_testing.reset_all()
        users_contributor_registry.clear()
        now = SimpleNamespace(seconds=1000.0)
        monkeypatch.setattr(health_probes, "time", SimpleNamespace(monotonic=lambda: now.seconds))
        answers: dict[str, tuple[int, int]] = {}

        def probe(moment: str) -> None:
            answers[moment] = (probe_client.status(health_port, "live"), probe_client.status(health_port, "ready"))

        def job_loop(*, stop, on_tick, **_selection) -> None:
            probe("started")
            now.seconds += 1800
            probe("in the longest job")
            now.seconds += 121
            probe("stuck")
            on_tick()
            probe("ticking again")
            stop.set()
            probe("stopping")

        monkeypatch.setattr(jobs_service, "run_job_worker", job_loop)

        worker.run_worker_process(stop=threading.Event())

        assert answers == {
            "started": (200, 200),
            "in the longest job": (200, 200),
            "stuck": (503, 200),
            "ticking again": (200, 200),
            "stopping": (200, 503),
        }
