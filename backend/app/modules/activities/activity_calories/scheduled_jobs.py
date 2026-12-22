"""Scheduled work owned by the activity-calories package."""

import core.database as core_database
import core.scheduler as core_scheduler
import modules.activities.activity_calories.service as activity_calories_service

SWEEP_LOCK_NAME = "calorie_sweep"

#: Minutes between two sweeps: a day.
SWEEP_INTERVAL_MINUTES = 24 * 60


def run_calorie_sweep() -> None:
    """Scheduled reconciliation net: settle the calories of every user's activities.

    Scheduler-invoked, with no request to carry a session, so this entry point opens it; the scheduler's lock keeps
    it to one replica.
    """
    with core_database.SessionLocal() as db:
        activity_calories_service.sweep(db)


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the calorie reconciliation jobs.

    Returns:
        The jobs to schedule.
    """
    return (
        core_scheduler.ScheduledJob(
            run_calorie_sweep,
            SWEEP_INTERVAL_MINUTES,
            "settle activity calories",
            lock_name=SWEEP_LOCK_NAME,
        ),
    )


def schedule_calorie_sweep() -> None:
    """Queue one calorie sweep, at startup and when a bulk import ends, shared by the requests made before it starts."""
    core_scheduler.run_once(
        run_calorie_sweep,
        job_id="endurain_calorie_sweep_oneshot",
        description="activity calorie sweep",
        lock_name=SWEEP_LOCK_NAME,
    )
