"""The health syncs' scheduled work: its recurring jobs and the startup pull, on the real scheduler."""

import jasil.runtime as jasil_runtime

import core.config as core_config
import core.scheduler as core_scheduler
import modules.health.health_ingestion.events as events
import modules.health.health_ingestion.scheduled_jobs as scheduled_jobs


def test_the_pull_runs_every_four_hours_and_the_redispatch_every_five_minutes_each_under_its_own_lock():
    jobs = {job.func: (job.minutes, job.lock_name) for job in scheduled_jobs.recurring_jobs()}

    assert jobs == {
        scheduled_jobs.sync_recent: (240, scheduled_jobs.RECENT_SYNC_LOCK),
        scheduled_jobs.redispatch_deferred: (5, scheduled_jobs.REDISPATCH_LOCK),
    }


def test_the_startup_pull_queues_every_linked_user_under_the_recurring_jobs_lock(linked, monkeypatch):
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    published = []
    jasil_runtime.get_active_platform().events.subscribe(events.HEALTH_SYNC_REQUESTED, published.append)

    scheduled_jobs.schedule_recent()

    job = core_scheduler.scheduler.get_job("endurain_health_recent_oneshot")
    try:
        assert job.args == (scheduled_jobs.RECENT_SYNC_LOCK, scheduled_jobs.sync_recent)
        job.func(*job.args)
    finally:
        job.remove()
    assert [event.payload["user_id"] for event in published] == [str(linked.id)]
