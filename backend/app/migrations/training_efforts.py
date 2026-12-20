"""Compute the training effort of the activities stored before it, as a resumable job.

The data migration the ``migrations`` table tracks as row 25, walked in bounded passes (:mod:`migrations.walk`), with
the API open: an activity whose effort is not stored yet shows its training load computed from its summary alone,
without the detail of its samples (the heart-rate histogram, the grade-adjusted speed and the grade-adjusted meters at
each heart rate), until the walk fills it. The effort is what training load reads of an activity's samples, stored when
the activity is created or its analysis is applied; the activities stored before the training load existed have none.
The data migration that detects the training thresholds of the stored activities
(:mod:`migrations.threshold_detection`) reads the efforts, so it waits for this walk, which requests it when it ends;
the detection that runs as activities are stored and every day does not wait.

The walk visits the activities that have samples in id order, one at a time, each in its own transaction, so a pass
checks its time budget after each. A visited activity is still listed, so the walk keeps the last activity it visited
in the platform state and the next pass resumes after it; a walk whose position is lost starts over, which computes
nothing twice: an activity with a current effort is skipped. The migration is marked executed when no activity with
samples is left after the position. An activity that is gone or has no samples, or whose effort is current, is counted
as skipped. A dependency that is out of reach or busy (:func:`migrations.outages.is_outage`) stops the pass with the
activity it hit not visited, so a later pass fills it; any other failure is logged and the walk moves on. A busy
dependency is counted per activity (:func:`migrations.outages.is_retried`): an activity it stops
:data:`migrations.outages.MAX_RETRIED_FAILURES` times is counted as failed and the walk moves on.
"""

import time
import uuid
from datetime import datetime

import jasil.providers as platform_providers
from jasil.events import Event
from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry

import core.database as core_database
import core.local_pool as core_local_pool
import core.logger as core_logger
import core.scheduler as core_scheduler
import migrations.crud as migrations_crud
import migrations.events as migrations_events
import migrations.outages as migrations_outages
import migrations.threshold_detection as migrations_threshold_detection
import migrations.walk as migrations_walk
import modules.training.training_load.migration_service as training_load_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this job completes; the Alembic revision that adds the row names the same id.
MIGRATION_ID = 25
#: Held by a pass for as long as it runs, so two passes, on two replicas or on a worker and the pool, never overlap.
LOCK_NAME = "training_efforts"
EFFORTS_SUBSCRIBER_ID = "migrations.training_efforts"

#: Activities listed at a time.
_BATCH_SIZE = 100


def shutdown_pool() -> None:
    """Stop the pool without waiting and drop a queued pass.

    A pass that is running ends within its time budget and queues no next one; the walk resumes at the next start or
    hourly request.
    """
    WALK.pool.shutdown()


def _read_position(state: platform_providers.StateProvider) -> uuid.UUID | None:
    """Return the last activity the walk visited, or ``None`` when it starts from the first.

    Args:
        state: The platform state provider the position is kept in.

    Returns:
        The activity id.

    Raises:
        StateBackendUnavailableError: When the state is out of reach, which stops the pass.
    """
    raw = state.get(migrations_walk.state_key(WALK, "position"))
    return None if raw is None else uuid.UUID(raw.decode())


def _write_position(activity_id: uuid.UUID, state: platform_providers.StateProvider) -> None:
    state.set(
        migrations_walk.state_key(WALK, "position"),
        str(activity_id).encode(),
        ttl_seconds=migrations_walk.STATE_TTL_SECONDS,
    )


def _count_left(state: platform_providers.StateProvider) -> int:
    """Count the activities the walk has not visited yet.

    Args:
        state: The platform state provider the walk's position is kept in.

    Returns:
        The activities with samples after the walk's position.

    Raises:
        StateBackendUnavailableError: When the state is out of reach.
    """
    return training_load_migration.count_activities_after(_read_position(state))


def run_batch(
    _storage: platform_providers.StorageProvider,
    _isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    time_budget: float | None,
) -> bool:
    """Compute the efforts of the activities after the walk's position, and complete the migration at the end.

    Lists the next activities and settles each one's effort until none are left or the time budget is spent. At least
    one activity is visited per call, so every pass makes progress.

    Args:
        _storage: Unused: the effort is computed from the stored samples, but every walk's pass is handed it.
        _isolation: Unused: the walk parses no file, but every walk's pass is handed it.
        state: The platform state provider the walk's position and totals are kept in.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when activities may be left and the caller must run it again; False when none are, the migration is
        executed and the threshold detection is requested.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the activity it hit is
            not visited.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    position = _read_position(state)
    if migrations_walk.is_walk_start(WALK, state):
        logger.info(
            "Training effort computation started",
            extra=core_logger.context(
                activities=training_load_migration.count_activities_after(position),
                migration=MIGRATION_ID,
                console=True,
            ),
        )
    counts = dict.fromkeys(WALK.totals, 0)
    try:
        finished, position = _walk(state, position, deadline, counts)
    finally:
        # Counted however the pass ends, an outage included, so the summary covers every activity the walk visited.
        totals = migrations_walk.add_to_totals(WALK, counts, state)
    summary = totals if totals is not None else counts
    if not finished:
        logger.info(
            "Training effort computation in progress",
            extra=migrations_walk.counts_context(
                WALK,
                summary,
                console=True,
                left=training_load_migration.count_activities_after(position),
            ),
        )
        return True
    migrations_walk.finish(WALK, state)
    logger.info(
        "Training effort computation finished", extra=migrations_walk.counts_context(WALK, summary, console=True)
    )
    if summary["failed"]:
        logger.error(
            "Training effort computation finished with activities whose effort could not be computed",
            extra=core_logger.context(failed=summary["failed"], migration=MIGRATION_ID, console=True),
        )
    migrations_threshold_detection.request_threshold_detection()
    return False


def _walk(
    state: platform_providers.StateProvider,
    position: uuid.UUID | None,
    deadline: float | None,
    counts: dict[str, int],
) -> tuple[bool, uuid.UUID | None]:
    """Settle the efforts after a position one activity at a time, counting what each one gave.

    Args:
        state: The platform state provider the walk's position and the retried failures of an activity are kept in.
        position: The last activity the walk visited, or ``None`` to start from the first.
        deadline: The ``time.monotonic()`` after which to stop, or ``None`` to run to the end.
        counts: The pass's counts by name; updated in place as each activity is visited.

    Returns:
        Whether no activities are left, and the last activity visited.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the activity it hit is
            not visited.
    """
    while True:
        stamps = training_load_migration.list_samples_stamps_after(position, _BATCH_SIZE)
        if not stamps:
            return True, position
        for activity_id, stored_at in stamps:
            try:
                filled = training_load_migration.settle_effort_if_missing(activity_id, stored_at)
            except Exception as err:
                if migrations_outages.is_retried(err, WALK.name, activity_id, state):
                    raise
                logger.error(
                    "Could not compute the training effort of an activity; the walk moves on",
                    exc_info=err,
                    extra=core_logger.context(activity_id=activity_id, migration=MIGRATION_ID, console=True),
                )
                counts["failed"] += 1
            else:
                counts["filled" if filled else "skipped"] += 1
            position = activity_id
            _write_position(activity_id, state)
            migrations_outages.forget_retried_failures(WALK.name, activity_id, state)
            if deadline is not None and time.monotonic() >= deadline:
                return False, position


def _is_due() -> bool:
    """Return whether the walk has work: its migration is not executed.

    Returns:
        True when a pass is to be requested.
    """
    with core_database.SessionLocal() as db:
        return any(migration.id == MIGRATION_ID for migration in migrations_crud.get_migrations_not_executed(db))


def request_training_efforts() -> None:
    """Ask for the walk to run while it has work (:func:`migrations.walk.request`)."""
    migrations_walk.request(WALK)


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the hourly request, the net for a pass lost, dead-lettered or stopped, and for a request not made.

    Returns:
        The jobs to schedule.
    """
    return (
        migrations_walk.recurring_job(
            WALK,
            request_training_efforts,
            "request the training efforts of the activities stored before them while the migration is not executed",
        ),
    )


def handle_training_efforts_requested(event: Event) -> None:
    """Durable handler: run one bounded pass of the walk (:func:`migrations.walk.handle_requested`).

    Args:
        event: The ``migrations.training_efforts_requested`` event.
    """
    migrations_walk.handle_requested(WALK, event)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the walk as a durable job subscriber on the enrichment queue.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    migrations_walk.register(WALK, handle_training_efforts_requested, registry)


def _request_id(now: datetime) -> str:
    return f"training-efforts-{now:%Y%m%d%H}"


WALK = migrations_walk.Walk(
    name=LOCK_NAME,
    migration_id=MIGRATION_ID,
    subscriber_id=EFFORTS_SUBSCRIBER_ID,
    requested_event=migrations_events.TRAINING_EFFORTS_REQUESTED,
    payload=migrations_events.TrainingEffortsRequestedPayload,
    request_id=_request_id,
    is_due=_is_due,
    remaining=_count_left,
    run_batch=run_batch,
    pool=core_local_pool.BoundedPool("training-efforts", workers=1, max_pending=2),
    totals=("filled", "skipped", "failed"),
    kept_state=("position",),
)

DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (migrations_walk.subscriber_net(WALK),)
