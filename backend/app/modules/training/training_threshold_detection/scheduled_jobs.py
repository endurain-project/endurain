"""Scheduled work owned by the training threshold detection package."""

import core.database as core_database
import core.scheduler as core_scheduler
import modules.training.training_threshold_detection.service as detection_service

SWEEP_LOCK_NAME = "threshold_detection_sweep"

#: Minutes between two sweeps: a day.
SWEEP_INTERVAL_MINUTES = 24 * 60


def run_detection_sweep() -> None:
    """Scheduled reconciliation net: settle the detected thresholds of every user who has activities.

    Scheduler-invoked, with no request to carry a session, so this entry point opens it; the scheduler's lock keeps
    it to one replica.
    """
    with core_database.SessionLocal() as db:
        detection_service.sweep(db)


def schedule_detection_sweep() -> None:
    """Queue one detection sweep, shared by the requests made before it starts."""
    core_scheduler.run_once(
        run_detection_sweep,
        job_id="endurain_threshold_detection_oneshot",
        description="threshold detection sweep",
        lock_name=SWEEP_LOCK_NAME,
    )


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the threshold detection reconciliation jobs.

    Returns:
        The jobs to schedule.
    """
    return (
        core_scheduler.ScheduledJob(
            run_detection_sweep,
            SWEEP_INTERVAL_MINUTES,
            "detect training thresholds",
            lock_name=SWEEP_LOCK_NAME,
        ),
    )
