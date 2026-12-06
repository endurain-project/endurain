"""Merge the activities of one effort that were stored apart before v0.22, as a resumable job.

The data migration the ``migrations`` table tracks as row 16. v0.22 attaches a recording of an effort its owner already
has to the activity they have, but two recordings stored before it stay two activities: a device file and a GPX upload
of one run, or a duplicate stored hidden. This merges each such pair (``activity_ingestion.merge_service``); a pair
whose owner-filled fields conflict is left apart and logged.

It runs once the reprocess (row 15) is executed, as the matching reads the starts, ends and sports the reprocess
recomputes. Like the reprocess, startup and an hourly scheduled job only request it: with durable jobs
(``JOBS_ENABLED``) a request a worker runs in bounded passes, otherwise bounded passes on a pool of its own, each
queuing the next while users are left, so the API serves meanwhile. A pass runs under a distributed lock, so two never
run at once.

The walk visits the users who own activities in id order, one at a time, and keeps the last one it finished in the
platform state, so the next pass resumes after it. A walk whose position is lost starts over, which merges nothing
twice: a merged pair is gone. The migration is marked executed when no user is left. A dependency that is out of reach
or busy stops the pass with the user it hit not finished, so a later pass merges that user; any other failure is
logged and the walk moves on.
"""

import time
import uuid
from datetime import UTC, timedelta

import jasil.event_versioning as platform_event_versioning
import jasil.providers as platform_providers
import jasil.publisher as platform_publisher
import jasil.runtime as platform_runtime
from jasil.events import Event
from jasil.jobs import ContinueJob, DeferJob
from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry

import core.attempt_state as core_attempt_state
import core.config as core_config
import core.database as core_database
import core.job_queues as core_job_queues
import core.local_pool as core_local_pool
import core.logger as core_logger
import core.scheduler as core_scheduler
import migrations.activity_reprocess as migrations_activity_reprocess
import migrations.crud as migrations_crud
import migrations.events as migrations_events
import migrations.outages as migrations_outages
import migrations.service as migrations_service
import migrations.utils as migrations_utils
import modules.activities.activity_ingestion.migration_service as activity_ingestion_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this job completes; the Alembic revision that adds the row names the same id.
MIGRATION_ID = 16
#: Held by a pass for as long as it runs, so two passes, on two replicas or on a worker and the pool, never overlap.
LOCK_NAME = "activity_merge"
#: Held by the scheduler while the hourly request runs; not ``LOCK_NAME``, which the pass the request starts takes.
REQUEST_LOCK_NAME = "activity_merge_request"
MERGE_SUBSCRIBER_ID = "migrations.activity_merge"

#: Users listed at a time.
_BATCH_SIZE = 20

#: How long a durable pass a busy dependency stopped waits before it runs again.
_BUSY_RETRY_SECONDS = 60

#: What a walk counts across its passes, kept in the platform state until the pass that finishes it reports them.
_TOTALS = ("users", "merged", "conflicts", "unmovable", "failed")

#: How long a walk's position and totals are kept after its latest pass: longer than any pause the hourly request
#: resumes.
_STATE_TTL_SECONDS = 30 * 24 * 3600

# One pass at a time is all the lock allows. The pool holds the pass running and one queued after it: the next pass a
# pass with work left queues before its own slot is freed, or a request made meanwhile. A request beyond that is
# dropped, as the queued pass walks what it would have.
_pool = core_local_pool.BoundedPool("activity-merge", workers=1, max_pending=2)


def shutdown_pool() -> None:
    """Stop the pool without waiting and drop a queued pass.

    A pass that is running ends within its time budget and queues no next one; the walk resumes at the next start or
    hourly request.
    """
    _pool.shutdown()


def _is_outage(err: Exception) -> bool:
    """Return whether an error stops the pass for a later one to retry the user it hit.

    Args:
        err: What merging a user's activities, or keeping the walk's position, raised.

    Returns:
        True for a dependency that is out of reach or busy (:func:`migrations.outages.is_outage`), the platform state
        the position is kept in included.
    """
    return migrations_outages.is_outage(err) or isinstance(err, platform_providers.StateBackendUnavailableError)


def _state_key(name: str) -> str:
    return core_attempt_state.key("migrations", "activity_merge", name)


def _total_key(name: str) -> str:
    return _state_key(f"total:{name}")


def _read_position(state: platform_providers.StateProvider) -> uuid.UUID | None:
    """Return the last user the walk finished, or ``None`` when it starts from the first.

    Args:
        state: The platform state provider the position is kept in.

    Returns:
        The user id.

    Raises:
        StateBackendUnavailableError: When the state is out of reach, which stops the pass.
    """
    raw = state.get(_state_key("position"))
    return None if raw is None else uuid.UUID(raw.decode())


def _write_position(user_id: uuid.UUID, state: platform_providers.StateProvider) -> None:
    state.set(_state_key("position"), str(user_id).encode(), ttl_seconds=_STATE_TTL_SECONDS)


def _counts_context(counts: dict[str, int], **fields: object) -> dict[str, object]:
    """Return the console log context of a pass's or a walk's counts.

    Args:
        counts: The counts by name.
        **fields: Further fields of the record.

    Returns:
        The context, with the migration it belongs to.
    """
    return core_logger.context(counts, migration=MIGRATION_ID, console=True, **fields)


def _is_walk_start(state: platform_providers.StateProvider) -> bool:
    """Return whether no pass of the walk has added to its totals yet, so this pass starts it.

    Args:
        state: The platform state provider the totals are kept in.

    Returns:
        True when the totals are not in the state.
    """
    return state.get(_total_key(_TOTALS[0])) is None


def _add_to_totals(counts: dict[str, int], state: platform_providers.StateProvider) -> dict[str, int] | None:
    """Add one pass's counts to its walk's totals, which every pass and replica shares.

    Args:
        counts: What the pass counted, by name.
        state: The platform state provider the totals are kept in.

    Returns:
        The walk's totals so far; ``None`` while the state is out of reach, when the pass's counts are not added.
    """
    try:
        return {
            name: state.incr(_total_key(name), amount=counts[name], ttl_seconds=_STATE_TTL_SECONDS) for name in _TOTALS
        }
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not add a pass of the activity merge to its totals; the summary leaves the pass out",
            exc_info=err,
            extra=core_logger.context(counts, migration=MIGRATION_ID),
        )
        return None


def _clear_state(state: platform_providers.StateProvider) -> None:
    """Drop a finished walk's position and totals, so a later walk starts afresh; while the state is down they expire.

    Args:
        state: The platform state provider they are kept in.
    """
    try:
        for name in _TOTALS:
            state.delete(_total_key(name))
        state.delete(_state_key("position"))
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not drop the state of a finished activity merge; it expires",
            exc_info=err,
            extra=core_logger.context(migration=MIGRATION_ID),
        )


def _mark_executed() -> None:
    """Record the migration as executed, in a session of its own."""
    with core_database.SessionLocal() as db:
        migrations_service.mark_executed(MIGRATION_ID, db)


def run_batch(
    storage: platform_providers.StorageProvider, state: platform_providers.StateProvider, time_budget: float | None
) -> bool:
    """Merge the activities of one effort of the users after the walk's position, and complete the migration at the end.

    Lists the next users and merges each one's activities until none are left or the time budget is spent. At least one
    user is finished per call, so every pass makes progress.

    Args:
        storage: The blob-storage provider the activities' media is stored in.
        state: The platform state provider the walk's position and totals are kept in.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when users may be left and the caller must run it again; False when none are, and the migration is
        executed.

    Raises:
        Exception: A dependency out of reach or busy (:func:`_is_outage`); the user it hit is not finished.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    position = _read_position(state)
    if _is_walk_start(state):
        logger.info(
            "Activity merge started",
            extra=core_logger.context(
                users=activity_ingestion_migration.count_owners_after(position), migration=MIGRATION_ID, console=True
            ),
        )
    counts = dict.fromkeys(_TOTALS, 0)
    try:
        finished, position = _walk(storage, state, position, deadline, counts)
    finally:
        # Counted however the pass ends, an outage included, so the summary covers every user the walk finished.
        totals = _add_to_totals(counts, state)
    summary = totals if totals is not None else counts
    if not finished:
        logger.info(
            "Activity merge in progress",
            extra=_counts_context(summary, left=activity_ingestion_migration.count_owners_after(position)),
        )
        return True
    _mark_executed()
    logger.info("Activity merge finished", extra=_counts_context(summary))
    if summary["failed"]:
        logger.error(
            "Activity merge finished with users whose activities could not be merged",
            extra=core_logger.context(failed=summary["failed"], migration=MIGRATION_ID, console=True),
        )
    _clear_state(state)
    return False


def _walk(
    storage: platform_providers.StorageProvider,
    state: platform_providers.StateProvider,
    position: uuid.UUID | None,
    deadline: float | None,
    counts: dict[str, int],
) -> tuple[bool, uuid.UUID | None]:
    """Merge the activities of the users after a position one user at a time, counting what each one gave.

    Args:
        storage: The blob-storage provider the activities' media is stored in.
        state: The platform state provider the walk's position is kept in.
        position: The last user the walk finished, or ``None`` to start from the first.
        deadline: The ``time.monotonic()`` after which to stop, or ``None`` to run to the end.
        counts: The pass's counts by name; updated in place as each user is finished.

    Returns:
        Whether no user is left, and the last user finished.

    Raises:
        Exception: A dependency out of reach or busy (:func:`_is_outage`); the user it hit is not finished.
    """
    while True:
        user_ids = activity_ingestion_migration.list_owner_ids_after(position, _BATCH_SIZE)
        if not user_ids:
            return True, position
        for user_id in user_ids:
            try:
                merged = activity_ingestion_migration.merge_same_efforts(user_id, storage)
            except Exception as err:
                if _is_outage(err):
                    raise
                logger.error(
                    "Could not merge the activities of one effort of a user; the walk moves on",
                    exc_info=err,
                    extra=core_logger.context(user_id=user_id, migration=MIGRATION_ID, console=True),
                )
                counts["failed"] += 1
            else:
                counts["merged"] += merged.merged
                counts["conflicts"] += merged.conflicts
                counts["unmovable"] += merged.unmovable
            counts["users"] += 1
            position = user_id
            _write_position(user_id, state)
            if deadline is not None and time.monotonic() >= deadline:
                return False, position


def run_pass(
    storage: platform_providers.StorageProvider,
    state: platform_providers.StateProvider,
    lock: platform_providers.LockProvider,
    time_budget: float | None,
) -> bool:
    """Run :func:`run_batch` while holding the job's lock; a pass that finds it held does nothing.

    Args:
        storage: The blob-storage provider the activities' media is stored in.
        state: The platform state provider the walk's position and totals are kept in.
        lock: The coordination lock provider.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when the caller must run it again; False when it finished, or when another pass holds the lock and
        walks the users instead.
    """
    with lock.try_acquire(LOCK_NAME) as acquired:
        if not acquired:
            logger.debug("Activity merge: another pass holds the lock")
            return False
        return run_batch(storage, state, time_budget)


def _is_due() -> bool:
    """Return whether the merge has work: it is not executed, and the reprocess it reads the results of is.

    Returns:
        True when a pass is to be requested.
    """
    with core_database.SessionLocal() as db:
        pending = {migration.id for migration in migrations_crud.get_migrations_not_executed(db)}
    return MIGRATION_ID in pending and migrations_activity_reprocess.MIGRATION_ID not in pending


def _run_pool_pass(
    storage: platform_providers.StorageProvider,
    state: platform_providers.StateProvider,
    lock: platform_providers.LockProvider,
) -> None:
    """Run one bounded pass on the pool, and queue the next while users are left and the pool runs.

    A dependency out of reach or busy ends the run with a warning; the hourly request starts it again.

    Args:
        storage: The blob-storage provider the activities' media is stored in.
        state: The platform state provider the walk's position and totals are kept in.
        lock: The coordination lock provider.

    Raises:
        Exception: Anything that is not a dependency out of reach or busy, which the pool logs.
    """
    try:
        remaining = run_pass(storage, state, lock, core_config.durable_pass_seconds())
    except Exception as err:
        if not _is_outage(err):
            raise
        logger.warning(
            "Activity merge stopped by an unavailable or busy dependency; the hourly request resumes it", exc_info=err
        )
        return
    if not remaining:
        return
    try:
        if _pool.submit_if_running(_run_pool_pass, storage, state, lock) is None:
            logger.debug("Activity merge: the pool is shutting down, so no next pass is queued")
    except core_local_pool.PoolFullError:
        logger.debug("Activity merge: a pass is already queued")


def request_merge() -> None:
    """Ask for the merge to run while it has work, without running any of it here.

    A startup task and an hourly scheduled job, so it must return at once. With durable jobs it publishes one request
    named after the hour it is made in, so every replica starting within the hour and the hourly tick queue a single
    pass between them, and a request lost or dead-lettered is replaced by a later hour's once its job's hold on the
    walk lapses (:func:`migrations.utils.hold_chain`). Without them it hands a pass to
    the module's pool; a pass already queued there makes the request redundant.
    """
    if not _is_due():
        logger.debug("Activity merge: not due, executed or waiting for the reprocess")
        return
    platform = platform_runtime.get_active_platform()
    if core_config.settings.JOBS_ENABLED:
        with core_database.SessionLocal() as db:
            payload = migrations_events.ActivityMergeRequestedPayload()
            platform_publisher.publish_committing(
                migrations_events.ACTIVITY_MERGE_REQUESTED,
                payload.model_dump(mode="json"),
                source="startup:activity_merge",
                db=db,
                commit=db.commit,
                schema_version=payload.SCHEMA_VERSION,
                event_id=f"activity-merge-{platform.clock.now().astimezone(UTC):%Y%m%d%H}",
            )
        return
    try:
        _pool.submit(_run_pool_pass, platform.storage, platform.state, platform.lock)
    except core_local_pool.PoolFullError:
        logger.debug("Activity merge: a pass is already queued")


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the hourly request, the net for a pass lost, dead-lettered or stopped, and for a reprocess that finished.

    Returns:
        The jobs to schedule.
    """
    return (
        core_scheduler.ScheduledJob(
            request_merge,
            60,
            "request the merge of the activities of one effort stored before v0.22 while it is not executed",
            lock_name=REQUEST_LOCK_NAME,
        ),
    )


def handle_merge_requested(event: Event) -> None:
    """Durable handler: run one bounded pass of the merge; an exception makes the worker retry it.

    Only the job holding the walk runs a pass (:func:`migrations.utils.hold_chain`); the job of any other request ends
    at once. A pass that spends its budget with users left ends with ``ContinueJob``, so the same job walks the rest.
    A busy dependency defers the job without spending an attempt; storage or the database out of reach propagates,
    and the worker defers the job for as long as the outage lasts.

    Args:
        event: The ``migrations.activity_merge_requested`` event.

    Raises:
        ContinueJob: When users may be left.
        DeferJob: When a busy dependency stopped the pass.
    """
    platform_event_versioning.parse_payload(migrations_events.ActivityMergeRequestedPayload, event)
    platform = platform_runtime.get_active_platform()
    if not migrations_utils.hold_chain(LOCK_NAME, event.event_id, platform.state):
        logger.debug("Activity merge: the job of another request walks the users")
        return
    try:
        remaining = run_pass(platform.storage, platform.state, platform.lock, core_config.durable_pass_seconds())
    except Exception as err:
        if not migrations_outages.is_busy(err):
            raise
        raise DeferJob(
            platform.clock.now() + timedelta(seconds=_BUSY_RETRY_SECONDS),
            reason=f"activity merge stopped by a busy dependency: {type(err).__name__}",
        ) from err
    if remaining:
        raise ContinueJob(reason="activity merge pass finished with users left")
    migrations_utils.release_chain(LOCK_NAME, event.event_id, platform.state)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the merge as a durable job subscriber on the enrichment queue, the one for work nobody waits on.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    registry.register(
        migrations_events.ACTIVITY_MERGE_REQUESTED,
        MERGE_SUBSCRIBER_ID,
        handle_merge_requested,
        queue=core_job_queues.ENRICHMENT,
    )


DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (
    DurableSubscriberNet(
        MERGE_SUBSCRIBER_ID,
        None,
        exempt_reason=(
            "Every API start and an hourly scheduled job request the merge again while it is not executed, so a lost "
            "or dead-lettered request is replaced within the hour."
        ),
    ),
)
