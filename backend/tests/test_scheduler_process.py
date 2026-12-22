"""The ``APP_ROLE=scheduler`` entry point: what it runs, what it refuses and how it stops.

Two scheduler processes beside each other need Redis, which ``tests/distributed`` runs for real.
"""

import asyncio
import threading
import time
from pathlib import Path

import jasil.runtime as platform_runtime
import jasil.testing as jasil_testing
import pytest
import sqlalchemy as sa
from sqlalchemy import text

import bootstrap
import core.config as core_config
import core.scheduler as core_scheduler
import module_registry as runtime_module_registry
import modules.users.contributor_registry as users_contributor_registry
import scheduler as scheduler_process
from tests._helpers import alembic_chain
from tests._helpers import probes as probe_client

_APP_DIR = Path(__file__).resolve().parents[1] / "app"
_JOB_MAINTENANCE = {"jasil_outbox_relay", "jasil_job_reaper", "jasil_dead_letter_delivery"}


@pytest.fixture(autouse=True)
def health_port(monkeypatch) -> int:
    """A free port for the probes, so that schedulers of parallel tests do not collide."""
    port = probe_client.free_port()
    monkeypatch.setattr(core_config.settings, "HEALTH_PORT", port)
    return port


@pytest.fixture(autouse=True)
def fresh_process(committed_sessions, monkeypatch):
    """A process that registered and scheduled nothing yet, with the settings a dedicated scheduler accepts."""
    monkeypatch.chdir(_APP_DIR)
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    monkeypatch.setattr(core_config.settings, "JOBS_RUN_IN_PROCESS_WORKER", False)
    # The harness has no Redis: this one process keeps the state it would share.
    monkeypatch.setattr(core_config.settings, "ENVIRONMENT", "development")
    jasil_testing.reset_all()
    users_contributor_registry.clear()
    core_scheduler.stop_scheduler()
    core_scheduler.scheduler.remove_all_jobs()
    yield
    core_scheduler.stop_scheduler()
    core_scheduler.scheduler.remove_all_jobs()


async def _run_until(condition, stop: threading.Event) -> None:
    """Run the process until a condition holds, then stop it and wait until it has ended."""
    process = asyncio.create_task(scheduler_process.run_scheduler_process(stop))
    try:
        async with asyncio.timeout(60):
            while not condition():
                if process.done():
                    break
                await asyncio.sleep(0.02)
    finally:
        stop.set()
        await process


def _scheduled_ids() -> set[str]:
    return {job.id for job in core_scheduler.scheduler.get_jobs()}


async def test_it_schedules_every_recurring_job_the_relay_and_the_reaper_and_runs_the_startup_tasks(app_log):
    stop = threading.Event()
    ran: list[set[str]] = []

    def started() -> bool:
        if "Scheduler started" not in app_log.text:
            return False
        ran.append(_scheduled_ids())
        return True

    await _run_until(started, stop)

    declared = {
        core_scheduler._scheduler_job_id(job.description)
        for job in (*core_scheduler.platform_jobs(), *runtime_module_registry.recurring_jobs())
    }
    assert declared | _JOB_MAINTENANCE <= ran[0]
    messages = {record.getMessage() for record in app_log.records}
    assert {task.description for task in runtime_module_registry.startup_tasks()} <= messages
    assert "Startup task failed" not in messages


async def test_it_runs_the_audit_maintenance_and_stops_cleanly(committed_sessions):
    stop = threading.Event()

    def maintained() -> bool:
        with committed_sessions() as db:
            return db.scalar(text("SELECT retention_days FROM jasil_instance WHERE id = 1")) is not None

    await _run_until(maintained, stop)

    assert maintained()
    assert not core_scheduler.scheduler.running
    assert not platform_runtime.is_platform_active()


async def test_it_schedules_nothing_when_stopped_while_the_schema_is_behind(committed_sessions):
    with committed_sessions() as db:
        db.execute(
            sa.update(sa.table("alembic_version", sa.column("version_num"))).values(
                version_num=alembic_chain.V0_22_HEAD
            )
        )
        db.commit()
    stop = threading.Event()
    stop.set()

    await scheduler_process.run_scheduler_process(stop)

    assert _scheduled_ids() == set()
    assert not platform_runtime.is_platform_active()


async def test_it_refuses_to_start_without_durable_jobs(monkeypatch):
    """Without them the API's own pools run the work, and a second process would take it for orphaned."""
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)

    with pytest.raises(OSError, match="APP_ROLE=scheduler requires JOBS_ENABLED=true"):
        await scheduler_process.run_scheduler_process(threading.Event())

    assert _scheduled_ids() == set()


async def test_its_probes_answer_until_it_is_told_to_stop(health_port, app_log):
    stop = threading.Event()
    process = asyncio.create_task(scheduler_process.run_scheduler_process(stop))
    async with asyncio.timeout(60):
        while "Scheduler started" not in app_log.text:
            await asyncio.sleep(0.02)
    running = [probe_client.status(health_port, name) for name in ("live", "ready")]
    stop.set()
    # Asked without giving the event loop a turn, so the process has not ended yet.
    stopping = probe_client.status(health_port, "ready")
    await process

    assert running == [200, 200]
    assert stopping == 503


async def test_a_blocked_event_loop_fails_the_liveness_probe(health_port, app_log, monkeypatch):
    """The recurring jobs run on the event loop, so one that blocks it stops them all."""
    monkeypatch.setattr(scheduler_process, "MAX_SILENCE_SECONDS", 0.5)
    monkeypatch.setattr(scheduler_process, "TICK_SECONDS", 0.05)
    stop = threading.Event()
    process = asyncio.create_task(scheduler_process.run_scheduler_process(stop))
    async with asyncio.timeout(60):
        while "Scheduler started" not in app_log.text:
            await asyncio.sleep(0.02)

    time.sleep(1)  # Blocks the loop on purpose.
    blocked = probe_client.status(health_port, "live")
    await asyncio.sleep(0.2)
    recovered = probe_client.status(health_port, "live")
    stop.set()
    await process

    assert (blocked, recovered) == (503, 200)


async def test_a_slow_startup_task_does_not_stop_the_loop(health_port, monkeypatch):
    monkeypatch.setattr(scheduler_process, "MAX_SILENCE_SECONDS", 0.5)
    monkeypatch.setattr(scheduler_process, "TICK_SECONDS", 0.05)
    running, finish = threading.Event(), threading.Event()

    def slow_tasks() -> None:
        running.set()
        finish.wait(30)

    monkeypatch.setattr(bootstrap, "run_startup_tasks", slow_tasks)
    stop = threading.Event()
    process = asyncio.create_task(scheduler_process.run_scheduler_process(stop))
    async with asyncio.timeout(60):
        while not running.is_set():
            await asyncio.sleep(0.02)
        await asyncio.sleep(1)

    live = probe_client.status(health_port, "live")
    finish.set()
    stop.set()
    await process

    assert live == 200
