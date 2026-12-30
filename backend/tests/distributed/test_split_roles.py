"""A deployment whose migrations and scheduler run in processes of their own, beside the API and the worker."""

import signal

import httpx2
import redis

import module_registry
from tests._helpers import probes as probe_client
from tests.distributed.cluster import ACTIVITY_CREATED_SUBSCRIBERS

_RUN_MARK = "endurain:scheduler:last-run:"


def test_replicas_that_do_not_migrate_wait_for_the_migration_step_then_serve_without_scheduling(split_cluster):
    replicas = split_cluster.start_apis(2, distributed=True)

    for replica in replicas:
        log = split_cluster.log(replica)
        assert "waiting for another process to migrate it" in log
        assert "Added a scheduler job" not in log
        assert "Scheduled a one-shot job" not in log
        assert httpx2.get(f"http://127.0.0.1:{replica.port}/api/v1/health", timeout=10).status_code == 200
    assert split_cluster.migration.popen.returncode == 0
    assert "Database migrated" in split_cluster.log(split_cluster.migration)
    assert split_cluster.error_lines() == []


def test_an_upload_is_relayed_by_the_scheduler_and_imported_by_the_worker(split_cluster):
    split_cluster.start_api(distributed=True)
    split_cluster.start_worker(distributed=True)

    job_ids = split_cluster.accept_uploads(1, "split", distributed=True)

    assert split_cluster.wait_for_uploads(job_ids)
    assert split_cluster.job_status(job_ids[0]) == "completed"
    assert split_cluster.wait_for_durable_jobs(1 + len(ACTIVITY_CREATED_SUBSCRIBERS)), (
        "the upload job and its activity.created subscribers completed"
    )
    assert split_cluster.error_lines() == []


def test_two_schedulers_run_every_locked_job_and_none_of_them_twice(split_cluster):
    split_cluster.run_migration(distributed=True)
    schedulers = [split_cluster.start_scheduler(distributed=True, eager=True) for _ in range(2)]
    locks = {job.lock_name for job in module_registry.recurring_jobs() if job.lock_name is not None}
    client = redis.Redis.from_url(split_cluster.redis_url)

    def marked() -> set[str]:
        return {key.decode().split(_RUN_MARK)[1] for key in client.scan_iter(match=f"*{_RUN_MARK}*", count=1000)}

    def skipped() -> list[str]:
        return [
            line
            for process in schedulers
            for line in split_cluster.log(process).splitlines()
            if '"lock_name": "tests.probe"' in line and "Scheduler job skipped" in line
        ]

    assert split_cluster.wait_for(lambda: locks <= marked(), 60), f"never ran: {sorted(locks - marked())}"
    assert split_cluster.wait_for(skipped, 30), "the other scheduler came to the job and left it"
    assert sum(split_cluster.log(process).count("PROBE-RUN") for process in schedulers) == 1
    assert split_cluster.error_lines() == []


def test_the_migration_step_is_repeatable_and_a_refused_one_fails(split_cluster):
    first = split_cluster.run_migration(distributed=True)
    second = split_cluster.run_migration(distributed=True)
    with split_cluster.engine.begin() as connection:
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = 'not-a-revision'")
    refused = split_cluster.run_migration(distributed=True)

    assert (first.popen.returncode, second.popen.returncode, refused.popen.returncode) == (0, 0, 1)
    assert "Database migration failed" in split_cluster.log(refused)


def test_a_worker_and_a_scheduler_are_live_while_they_wait_and_ready_once_they_run(split_cluster):
    worker = split_cluster.start_worker(distributed=True)
    assert split_cluster.wait_for(lambda: "waiting for another process" in split_cluster.log(worker), 60)
    waiting = [probe_client.status(worker.port, name) for name in ("live", "ready")]

    split_cluster.run_migration(distributed=True)
    scheduler = split_cluster.start_scheduler(distributed=True)

    assert waiting == [200, 503]
    assert split_cluster.wait_for(lambda: probe_client.status(worker.port, "ready") == 200, 30)
    assert [probe_client.status(process.port, "live") for process in (worker, scheduler)] == [200, 200]
    assert probe_client.status(scheduler.port, "ready") == 200
    for process in (worker, scheduler):
        process.popen.send_signal(signal.SIGTERM)
        assert process.popen.wait(timeout=30) == 0
    assert split_cluster.error_lines() == []
