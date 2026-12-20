"""Detect the training thresholds of every user from the activities they stored, as a resumable job.

The data migration the ``migrations`` table tracks as row 23, walked in bounded passes (:mod:`migrations.walk`). The
thresholds detected from the activities (``training_threshold_detection``) are settled as each activity is stored from
v0.23 on; this walk settles each user once, from the activities stored before too. The API stays open while it runs: a
user the walk has not settled yet has no detected value, or the values an event or the daily sweep settled from the
peaks, efforts and heart-rate sources stored by then.

It runs once no walk it reads is pending: the detection reads the peaks the peaks walk (row 22) computes, the
activities the reprocess (row 15) and the merge (row 16) settle, the efforts the efforts walk (row 25) computes, from
which it deduces the threshold pace, and the heart-rate sources the sources walk (row 26) reads from the files, by which
it ranks the heart rates. A detection that ran earlier would read peaks, efforts or sources that are missing or
activities that are about to change. The merge, the peaks walk, the efforts walk and the sources walk each request it
when they end, as any of them may end last.

The walk visits the users who own activities in id order, one at a time, each in its own transaction, and keeps the
last one it finished in the platform state, so the next pass resumes after it. Settling a user is idempotent, so a user
settled twice, such as when the walk's position is lost and it starts over, ends with the same values. The migration is
marked executed when no user is left after the position. A dependency that is out of reach or busy
(:func:`migrations.outages.is_outage`) stops the pass with the user it hit not finished, so a later pass settles that
user; any other failure is logged and the walk moves on. A busy dependency is counted per user
(:func:`migrations.outages.is_retried`): a user it stops :data:`migrations.outages.MAX_RETRIED_FAILURES` times is
counted as failed and the walk moves on, so one user whose settling always meets, say, a statement timeout does not
hold back the users after them.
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
import migrations.walk as migrations_walk
import modules.training.training_threshold_detection.migration_service as training_threshold_detection_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this job completes; the Alembic revision that adds the row names the same id.
MIGRATION_ID = 23
#: Held by a pass for as long as it runs, so two passes, on two replicas or on a worker and the pool, never overlap.
LOCK_NAME = "threshold_detection"
DETECTION_SUBSCRIBER_ID = "migrations.threshold_detection"

#: The ``migrations`` rows the detection waits for: the activity reprocess, the activity merge, the activity peaks,
#: the training efforts and the activity heart-rate sources.
_WAITED_FOR = frozenset({15, 16, 22, 25, 26})
#: Users listed at a time.
_BATCH_SIZE = 20


def shutdown_pool() -> None:
    """Stop the pool without waiting and drop a queued pass.

    A pass that is running ends within its time budget and queues no next one; the walk resumes at the next start or
    hourly request.
    """
    WALK.pool.shutdown()


def _read_position(state: platform_providers.StateProvider) -> uuid.UUID | None:
    """Return the last user the walk finished, or ``None`` when it starts from the first.

    Args:
        state: The platform state provider the position is kept in.

    Returns:
        The user id.

    Raises:
        StateBackendUnavailableError: When the state is out of reach, which stops the pass.
    """
    raw = state.get(migrations_walk.state_key(WALK, "position"))
    return None if raw is None else uuid.UUID(raw.decode())


def _count_users_left(state: platform_providers.StateProvider) -> int:
    """Count the users the walk has not finished yet.

    Args:
        state: The platform state provider the walk's position is kept in.

    Returns:
        The users who own activities after the walk's position.

    Raises:
        StateBackendUnavailableError: When the state is out of reach.
    """
    return training_threshold_detection_migration.count_owners_after(_read_position(state))


def _write_position(user_id: uuid.UUID, state: platform_providers.StateProvider) -> None:
    state.set(
        migrations_walk.state_key(WALK, "position"),
        str(user_id).encode(),
        ttl_seconds=migrations_walk.STATE_TTL_SECONDS,
    )


def run_batch(
    _storage: platform_providers.StorageProvider,
    _isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    time_budget: float | None,
) -> bool:
    """Settle the detected thresholds of the users after the walk's position, and complete the migration at the end.

    Lists the next users and settles each one's thresholds until none are left or the time budget is spent. At least
    one user is finished per call, so every pass makes progress.

    Args:
        _storage: Unused: the detection reads the database, but every walk's pass is handed it.
        _isolation: Unused: no file is parsed, but every walk's pass is handed it.
        state: The platform state provider the walk's position and totals are kept in.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when users may be left and the caller must run it again; False when none are, and the migration is
        executed.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the user it hit is not
            finished.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    position = _read_position(state)
    if migrations_walk.is_walk_start(WALK, state):
        logger.info(
            "Threshold detection started",
            extra=core_logger.context(
                users=training_threshold_detection_migration.count_owners_after(position),
                migration=MIGRATION_ID,
                console=True,
            ),
        )
    counts = dict.fromkeys(WALK.totals, 0)
    try:
        finished, position = _walk(state, position, deadline, counts)
    finally:
        # Counted however the pass ends, an outage included, so the summary covers every user the walk finished.
        totals = migrations_walk.add_to_totals(WALK, counts, state)
    summary = totals if totals is not None else counts
    if not finished:
        logger.info(
            "Threshold detection in progress",
            extra=migrations_walk.counts_context(
                WALK, summary, console=True, left=training_threshold_detection_migration.count_owners_after(position)
            ),
        )
        return True
    migrations_walk.finish(WALK, state)
    logger.info("Threshold detection finished", extra=migrations_walk.counts_context(WALK, summary, console=True))
    if summary["failed"]:
        logger.error(
            "Threshold detection finished with users whose thresholds could not be settled",
            extra=core_logger.context(failed=summary["failed"], migration=MIGRATION_ID, console=True),
        )
    return False


def _walk(
    state: platform_providers.StateProvider,
    position: uuid.UUID | None,
    deadline: float | None,
    counts: dict[str, int],
) -> tuple[bool, uuid.UUID | None]:
    """Settle the detected thresholds of the users after a position one user at a time, counting the users settled.

    Args:
        state: The platform state provider the walk's position and the retried failures of a user are kept in.
        position: The last user the walk finished, or ``None`` to start from the first.
        deadline: The ``time.monotonic()`` after which to stop, or ``None`` to run to the end.
        counts: The pass's counts by name; updated in place as each user is finished.

    Returns:
        Whether no user is left, and the last user finished.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the user it hit is not
            finished.
    """
    while True:
        user_ids = training_threshold_detection_migration.list_owner_ids_after(position, _BATCH_SIZE)
        if not user_ids:
            return True, position
        for user_id in user_ids:
            try:
                training_threshold_detection_migration.settle_user(user_id)
            except Exception as err:
                if migrations_outages.is_retried(err, WALK.name, user_id, state):
                    raise
                logger.error(
                    "Could not settle the detected thresholds of a user; the walk moves on",
                    exc_info=err,
                    extra=core_logger.context(user_id=user_id, migration=MIGRATION_ID, console=True),
                )
                counts["failed"] += 1
            else:
                counts["settled"] += 1
            position = user_id
            _write_position(user_id, state)
            migrations_outages.forget_retried_failures(WALK.name, user_id, state)
            if deadline is not None and time.monotonic() >= deadline:
                return False, position


def _is_due() -> bool:
    """Return whether the detection has work: it is not executed, and no walk it reads is pending.

    The detection reads the peaks the peaks walk fills, the activities the reprocess and the merge settle, the
    efforts the efforts walk fills and the heart-rate sources the sources walk fills, so it waits for rows 15, 16, 22,
    25 and 26 to be executed.

    Returns:
        True when a pass is to be requested.
    """
    with core_database.SessionLocal() as db:
        pending = {migration.id for migration in migrations_crud.get_migrations_not_executed(db)}
    return MIGRATION_ID in pending and pending.isdisjoint(_WAITED_FOR)


def request_threshold_detection() -> None:
    """Ask for the detection to run while it has work (:func:`migrations.walk.request`)."""
    migrations_walk.request(WALK)


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the hourly request, the net for a pass lost, dead-lettered or stopped, and for a request not made.

    Returns:
        The jobs to schedule.
    """
    return (
        migrations_walk.recurring_job(
            WALK,
            request_threshold_detection,
            "request the detection of the training thresholds of the activities stored before v0.23 while not executed",
        ),
    )


def handle_threshold_detection_requested(event: Event) -> None:
    """Durable handler: run one bounded pass of the detection (:func:`migrations.walk.handle_requested`).

    Args:
        event: The ``migrations.threshold_detection_requested`` event.
    """
    migrations_walk.handle_requested(WALK, event)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the detection as a durable job subscriber on the enrichment queue.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    migrations_walk.register(WALK, handle_threshold_detection_requested, registry)


def _request_id(now: datetime) -> str:
    return f"threshold-detection-{now:%Y%m%d%H}"


WALK = migrations_walk.Walk(
    name=LOCK_NAME,
    migration_id=MIGRATION_ID,
    subscriber_id=DETECTION_SUBSCRIBER_ID,
    requested_event=migrations_events.THRESHOLD_DETECTION_REQUESTED,
    payload=migrations_events.ThresholdDetectionRequestedPayload,
    request_id=_request_id,
    is_due=_is_due,
    remaining=_count_users_left,
    run_batch=run_batch,
    pool=core_local_pool.BoundedPool("threshold-detection", workers=1, max_pending=2),
    totals=("settled", "failed"),
    kept_state=("position",),
)

DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (migrations_walk.subscriber_net(WALK),)
