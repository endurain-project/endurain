"""Scheduled work owned by the training-load package."""

from sqlalchemy.exc import SQLAlchemyError

import core.database as core_database
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import core.scheduler as core_scheduler
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.training.training_load.crud as training_load_crud
import modules.training.training_load.service as training_load_service

logger = core_logger.get_logger(__name__)

SWEEP_LOCK_NAME = "training_effort_sweep"

#: Minutes between two sweeps: a day.
SWEEP_INTERVAL_MINUTES = 24 * 60


def run_effort_sweep() -> None:
    """Scheduled reconciliation net: settle the effort of every activity with samples that has no current one.

    It reaches an activity whose event was missed, one restored from an archive, which publishes none, and one whose
    effort was computed by an older ``EFFORT_VERSION``. A failure on one activity is logged and the sweep goes on.

    Scheduler-invoked, with no request to carry a session, so this entry point opens it; the scheduler's lock keeps
    it to one replica.
    """
    settled = 0
    failed = 0
    with core_database.SessionLocal() as db:
        for page in core_pagination.iter_keyset_pages(
            lambda after_id: activity_streams_integration.list_activity_ids_with_samples(db, after_id=after_id),
            lambda activity_id: activity_id,
            page_size=core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
        ):
            current = training_load_crud.list_current_effort_ids(page, db)
            for activity_id in page:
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
    extra = core_logger.context(settled=settled, failed=failed)
    if settled or failed:
        logger.info("Training effort sweep complete", extra=extra)
    else:
        logger.debug("Training effort sweep complete", extra=extra)


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the training effort reconciliation jobs.

    Returns:
        The jobs to schedule.
    """
    return (
        core_scheduler.ScheduledJob(
            run_effort_sweep, SWEEP_INTERVAL_MINUTES, "settle training efforts", lock_name=SWEEP_LOCK_NAME
        ),
    )
