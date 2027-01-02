"""Scheduled work owned by the training-load package."""

import time

import jasil.runtime as platform_runtime
from sqlalchemy.exc import SQLAlchemyError

import core.database as core_database
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import core.scheduler as core_scheduler
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.training.training_load.constants as training_load_constants
import modules.training.training_load.crud as training_load_crud
import modules.training.training_load.recompute_claim_store as training_load_recompute_claim_store
import modules.training.training_load.service as training_load_service

logger = core_logger.get_logger(__name__)

SWEEP_LOCK_NAME = "training_effort_sweep"
LOAD_SWEEP_LOCK_NAME = "training_load_sweep"

#: Minutes between two passes of each sweep: an hour.
SWEEP_INTERVAL_MINUTES = 60


def run_effort_sweep() -> None:
    """Scheduled reconciliation net: settle the effort of the activities with samples whose effort is not current.

    A current effort is of the current ``EFFORT_VERSION`` and of the samples as they are stored now. It reaches an
    activity whose event was missed, whether it never had an effort or its samples were replaced after it, and one
    restored from an archive, which publishes none. A pass goes through the activities in id order from the first, for
    at most ``EFFORT_SWEEP_TIME_BUDGET_SECONDS``, the activity it is on finished, and the next pass takes the rest; the
    backfill after an upgrade is the data migration's walk, not this net. A failure on one activity is logged and the
    pass goes on to the next, so each is attempted at most once in a pass.

    Scheduler-invoked, with no request to carry a session, so this entry point opens it; the scheduler's lock keeps
    it to one replica.
    """
    deadline = time.monotonic() + training_load_constants.EFFORT_SWEEP_TIME_BUDGET_SECONDS
    settled = 0
    failed = 0
    with core_database.SessionLocal() as db:
        for page in core_pagination.iter_keyset_pages(
            lambda after_id: activity_streams_integration.list_samples_stamps(db, after_id=after_id),
            lambda stamp: stamp[0],
            page_size=core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
        ):
            activity_ids = [activity_id for activity_id, _ in page]
            trim_windows = activity_integration.get_trim_windows(activity_ids, db)
            current = training_load_crud.list_current_effort_ids(dict(page), db, trim_windows=trim_windows)
            for activity_id, _ in page:
                if activity_id in current:
                    continue
                try:
                    settled += training_load_service.settle_effort(activity_id, db)
                except core_exceptions.ProcessingError, SQLAlchemyError:
                    # A database or processing failure on one activity must not stop the rest; any other error is a bug.
                    db.rollback()
                    failed += 1
                    logger.exception(
                        "Could not settle the training effort of an activity; the sweep moves on",
                        extra=core_logger.context(activity_id=activity_id),
                    )
                if time.monotonic() >= deadline:
                    break
            if time.monotonic() >= deadline:
                break
    extra = core_logger.context(settled=settled, failed=failed)
    if settled or failed:
        logger.info("Training effort sweep complete", extra=extra)
    else:
        logger.debug("Training effort sweep complete", extra=extra)


def run_load_sweep() -> None:
    """Scheduled reconciliation net: recompute the stored daily loads left pending or computed longest ago.

    See :func:`modules.training.training_load.service.sweep_loads`. A pass runs for at most
    ``LOAD_SWEEP_TIME_BUDGET_SECONDS``, and the next pass takes the rest.

    Scheduler-invoked, with no request to carry a session, so this entry point opens it and resolves the state that
    holds the recompute claims; the scheduler's lock keeps it to one replica.
    """
    claims = training_load_recompute_claim_store.RecomputeClaimStore(platform_runtime.get_active_platform().state)
    with core_database.SessionLocal() as db:
        recomputed, failed = training_load_service.sweep_loads(
            claims, training_load_constants.LOAD_SWEEP_TIME_BUDGET_SECONDS, db
        )
    extra = core_logger.context(recomputed=recomputed, failed=failed)
    if recomputed or failed:
        logger.info("Training load sweep complete", extra=extra)
    else:
        logger.debug("Training load sweep complete", extra=extra)


def run_bulk_import_catch_up() -> None:
    """Settle the efforts and recompute the daily loads a bulk import may have lost, then announce the efforts.

    Each sweep runs under its own scheduler lock, so it never runs beside the scheduled pass: a lock another pass holds
    leaves the work to that pass. The loads follow the efforts, whose settling requests their recompute, and so does
    whatever reads the efforts, which ``training_load.efforts_caught_up`` tells.
    """
    core_scheduler.run_locked_job(SWEEP_LOCK_NAME, run_effort_sweep)
    core_scheduler.run_locked_job(LOAD_SWEEP_LOCK_NAME, run_load_sweep)
    with core_database.SessionLocal() as db:
        training_load_service.announce_efforts_caught_up(db)


def schedule_bulk_import_catch_up() -> None:
    """Queue one catch-up on the scheduler, shared by the imports that end before it starts."""
    core_scheduler.run_once(
        run_bulk_import_catch_up,
        job_id="endurain_training_load_catch_up_oneshot",
        description="training load catch-up after a bulk import",
    )


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the training effort and daily load reconciliation jobs.

    Returns:
        The jobs to schedule.
    """
    return (
        core_scheduler.ScheduledJob(
            run_effort_sweep, SWEEP_INTERVAL_MINUTES, "settle training efforts", lock_name=SWEEP_LOCK_NAME
        ),
        core_scheduler.ScheduledJob(
            run_load_sweep, SWEEP_INTERVAL_MINUTES, "recompute daily training loads", lock_name=LOAD_SWEEP_LOCK_NAME
        ),
    )
