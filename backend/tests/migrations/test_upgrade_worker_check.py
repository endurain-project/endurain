"""The hourly check that a running worker can finish the upgrade that keeps the API closed."""

import uuid

import jasil.runtime as platform_runtime
import pytest
from jasil.jobs.models import JobWorker

import core.config as core_config
import core.job_queues as core_job_queues
import migrations.upgrade_service as upgrade_service
import module_registry


@pytest.fixture
def dedicated_workers(monkeypatch) -> None:
    """Run the API with durable jobs consumed only by dedicated worker processes."""
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    monkeypatch.setattr(core_config.settings, "JOBS_RUN_IN_PROCESS_WORKER", False)


def _worker(committed_sessions, queues: list[str] | None, *, stopped: bool = False) -> None:
    now = platform_runtime.get_active_platform().clock.now()
    with committed_sessions() as db:
        db.add(
            JobWorker(
                instance_id=str(uuid.uuid4()),
                started_at=now,
                last_heartbeat_at=now,
                stopped_at=now if stopped else None,
                queues=queues,
            )
        )
        db.commit()


def _errors(caplog) -> list:
    return [record for record in caplog.records if record.levelname == "ERROR"]


@pytest.mark.usefixtures("upgrade_pending", "dedicated_workers")
class TestWhileTheUpgradeIsPending:
    def test_no_running_worker_on_the_queue_of_its_passes_is_an_error(self, committed_sessions, caplog):
        _worker(committed_sessions, [core_job_queues.DEFAULT, core_job_queues.BACKGROUND])
        _worker(committed_sessions, None, stopped=True)

        upgrade_service.report_an_upgrade_no_worker_runs()

        [error] = _errors(caplog)
        assert error.queue == core_job_queues.ENRICHMENT

    @pytest.mark.parametrize("queues", [None, [core_job_queues.ENRICHMENT]])
    def test_a_running_worker_on_that_queue_is_enough(self, committed_sessions, caplog, queues):
        _worker(committed_sessions, queues)

        upgrade_service.report_an_upgrade_no_worker_runs()

        assert _errors(caplog) == []


@pytest.mark.usefixtures("dedicated_workers")
def test_nothing_is_reported_once_the_upgrade_is_done(caplog):
    upgrade_service.report_an_upgrade_no_worker_runs()

    assert _errors(caplog) == []


@pytest.mark.usefixtures("upgrade_pending")
def test_nothing_is_reported_when_the_api_runs_the_jobs_itself(caplog):
    upgrade_service.report_an_upgrade_no_worker_runs()

    assert _errors(caplog) == []


def test_it_runs_every_hour_under_a_lock_from_the_migrations_module():
    [job] = upgrade_service.recurring_jobs()

    assert (job.func, job.minutes) == (upgrade_service.report_an_upgrade_no_worker_runs, 60)
    assert job.lock_name is not None
    assert job in module_registry.recurring_jobs()
