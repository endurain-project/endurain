"""Run a data migration that walks the database in bounded passes, as a resumable job.

A boot handler would hold startup, and every replica waiting for the migration lock, for as long as a walk takes, so
startup and an hourly scheduled job only *request* a walk while it has work. With durable jobs (``JOBS_ENABLED``) a
request publishes one event named after the hour, and the job of the request that holds the walk runs it in bounded
passes, continuing itself as the same job until the walk ends. Without them a request hands a pass to the walk's own
pool, and each pass with work left queues the next. Either way the API serves meanwhile, and a pass runs under the
walk's distributed lock, so two never run at once.

A walk defines what one pass does (:attr:`Walk.run_batch`); this module runs the passes, keeps the walk's totals in the
platform state, which every pass and replica shares, and decides which errors stop a pass for a later one to retry
(:func:`migrations.outages.is_outage`).
"""

import enum
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jasil.event_versioning as platform_event_versioning
import jasil.providers as platform_providers
import jasil.publisher as platform_publisher
import jasil.runtime as platform_runtime
from jasil.event_versioning import VersionedPayload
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
import migrations.outages as migrations_outages
import migrations.service as migrations_service

logger = core_logger.get_logger(__name__)

#: How long a walk's totals, and any other state it keeps, are kept after its latest pass: longer than any pause the
#: hourly request resumes.
STATE_TTL_SECONDS = 30 * 24 * 3600

#: How long the job walking a data migration keeps the walk after its latest pass began. A job that stopped (dead
#: letter, lost worker) gives the walk up after it, to the job of a later hourly request.
CHAIN_LEASE_SECONDS = 3600

#: How long a durable pass a busy dependency or a held lock stopped waits before it runs again.
_BUSY_RETRY_SECONDS = 60


@dataclass(frozen=True, kw_only=True)
class Walk:
    """A data migration walked in bounded passes.

    Attributes:
        name: Names the walk's lock, its state, its request's scheduler lock and its job chain.
        migration_id: The ``migrations`` row the walk completes; the Alembic revision that adds the row names it too.
        subscriber_id: The durable subscriber of the walk's requests.
        requested_event: The event a request publishes.
        payload: The request event's payload model.
        request_id: The event id of a request made at an instant, the same for every request of one hour.
        is_due: Whether the walk has work, so a pass is requested.
        remaining: ``(state)`` -> how much work the walk has left, in its own unit (activities, users), for the status
            of an upgrade that closes the API (:mod:`migrations.upgrade_service`).
        run_batch: One pass: ``(storage, isolation, state, time_budget)`` -> whether work is left. It raises an outage
            (:func:`migrations.outages.is_outage`) for a later pass to retry.
        pool: The pool that runs the passes without durable jobs. One pass at a time is all the lock allows, so it
            holds the pass running and one queued after it; a request beyond that is dropped, as the queued pass walks
            what it would have.
        totals: What the walk counts across its passes.
        kept_state: The names of the state the walk keeps besides its totals, cleared with them when it ends.
    """

    name: str
    migration_id: int
    subscriber_id: str
    requested_event: str
    payload: type[VersionedPayload]
    request_id: Callable[[datetime], str]
    is_due: Callable[[], bool]
    remaining: Callable[[platform_providers.StateProvider], int]
    run_batch: Callable[
        [
            platform_providers.StorageProvider,
            platform_providers.IsolationProvider,
            platform_providers.StateProvider,
            float | None,
        ],
        bool,
    ]
    pool: core_local_pool.BoundedPool
    totals: tuple[str, ...]
    kept_state: tuple[str, ...]


def state_key(walk: Walk, name: str) -> str:
    """Return the platform state key of a value a walk keeps.

    Args:
        walk: The walk.
        name: What is kept.

    Returns:
        The key.
    """
    return core_attempt_state.key("migrations", walk.name, name)


def _total_key(walk: Walk, name: str) -> str:
    return state_key(walk, f"total:{name}")


def counts_context(walk: Walk, counts: dict[str, int], *, console: bool = False, **fields: object) -> dict[str, object]:
    """Return the log context of a pass's or a walk's counts.

    Args:
        walk: The walk.
        counts: The counts by name.
        console: Mirror the record to the console, for a line the operator follows the walk by.
        **fields: Further fields of the record.

    Returns:
        The context, with the migration it belongs to.
    """
    return core_logger.context(counts, migration=walk.migration_id, console=console, **fields)


def is_walk_start(walk: Walk, state: platform_providers.StateProvider) -> bool:
    """Return whether no pass of the walk has added to its totals yet, so this pass starts it.

    Args:
        walk: The walk.
        state: The platform state provider the totals are kept in.

    Returns:
        True when the totals are not in the state; False while the state is out of reach, so a start is not reported
        by every pass of an outage.
    """
    try:
        return state.get(_total_key(walk, walk.totals[0])) is None
    except platform_providers.StateBackendUnavailableError as err:
        logger.debug(
            "Could not read whether a data migration walk has started; the start is not reported",
            exc_info=err,
            extra=core_logger.context(walk=walk.name, migration=walk.migration_id),
        )
        return False


def add_to_totals(walk: Walk, counts: dict[str, int], state: platform_providers.StateProvider) -> dict[str, int] | None:
    """Add one pass's counts to its walk's totals.

    Args:
        walk: The walk.
        counts: What the pass counted, by name.
        state: The platform state provider the totals are kept in.

    Returns:
        The walk's totals so far; ``None`` while the state is out of reach, when the pass's counts are not added.
    """
    try:
        return {
            name: state.incr(_total_key(walk, name), amount=counts[name], ttl_seconds=STATE_TTL_SECONDS)
            for name in walk.totals
        }
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not add a pass of a data migration to its totals; the summary leaves the pass out",
            exc_info=err,
            extra=core_logger.context(counts, walk=walk.name, migration=walk.migration_id),
        )
        return None


def finish(walk: Walk, state: platform_providers.StateProvider) -> None:
    """Record the migration as executed, then drop the walk's state, so a later walk starts afresh.

    State the platform cannot drop while it is out of reach expires.

    Args:
        walk: The walk.
        state: The platform state provider the walk's state is kept in.
    """
    with core_database.SessionLocal() as db:
        migrations_service.mark_executed(walk.migration_id, db)
    try:
        for name in walk.totals:
            state.delete(_total_key(walk, name))
        for name in walk.kept_state:
            state.delete(state_key(walk, name))
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not drop the state of a finished data migration; it expires",
            exc_info=err,
            extra=core_logger.context(walk=walk.name, migration=walk.migration_id),
        )


class PassOutcome(enum.Enum):
    """How one pass of a walk ended.

    Attributes:
        WORK_LEFT: The pass spent its budget with work left, so another pass is to run.
        ENDED: The walk has no work left.
        LOCK_HELD: Another pass holds the walk's lock, so this one did nothing.
    """

    WORK_LEFT = enum.auto()
    ENDED = enum.auto()
    LOCK_HELD = enum.auto()


def run_pass(
    walk: Walk,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    lock: platform_providers.LockProvider,
    time_budget: float | None,
) -> PassOutcome:
    """Run one pass of a walk while holding its lock; a pass that finds the lock held does nothing.

    Args:
        walk: The walk.
        storage: The blob-storage provider.
        isolation: The isolation provider the pass runs work on untrusted input on.
        state: The platform state provider.
        lock: The coordination lock provider.
        time_budget: Seconds after which the pass stops, or ``None`` to run to the end.

    Returns:
        How the pass ended.
    """
    with lock.try_acquire(walk.name) as acquired:
        if not acquired:
            logger.debug(
                "Data migration pass skipped: another pass holds the lock", extra=core_logger.context(walk=walk.name)
            )
            return PassOutcome.LOCK_HELD
        return PassOutcome.WORK_LEFT if walk.run_batch(storage, isolation, state, time_budget) else PassOutcome.ENDED


def _run_pool_pass(
    walk: Walk,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    lock: platform_providers.LockProvider,
) -> None:
    """Run one bounded pass on the walk's pool, and queue the next while work is left and the pool runs.

    An outage ends the run with a warning; the hourly request starts it again. A pass that finds the lock held ends
    the run too: the pass holding it, on another process's pool, queues the next one itself.

    Args:
        walk: The walk.
        storage: The blob-storage provider.
        isolation: The isolation provider the pass runs work on untrusted input on.
        state: The platform state provider.
        lock: The coordination lock provider.

    Raises:
        Exception: Anything that is not an outage, which the pool logs.
    """
    try:
        outcome = run_pass(walk, storage, isolation, state, lock, core_config.durable_pass_seconds())
    except Exception as err:
        if not migrations_outages.is_outage(err):
            raise
        logger.warning(
            "Data migration stopped by an unavailable or busy dependency; the hourly request resumes it",
            exc_info=err,
            extra=core_logger.context(walk=walk.name),
        )
        return
    if outcome is not PassOutcome.WORK_LEFT:
        return
    try:
        if walk.pool.submit_if_running(_run_pool_pass, walk, storage, isolation, state, lock) is None:
            logger.debug(
                "Data migration: the pool is shutting down, so no next pass is queued",
                extra=core_logger.context(walk=walk.name),
            )
    except core_local_pool.PoolFullError:
        logger.debug("Data migration: a pass is already queued", extra=core_logger.context(walk=walk.name))


def request(walk: Walk) -> None:
    """Ask for a walk to run while it has work, without running any of it here.

    A startup task and an hourly scheduled job, so it must return at once. With durable jobs it publishes one request
    named after the hour it is made in, so every replica starting within the hour and the hourly tick queue a single
    pass between them, and a request lost or dead-lettered is replaced by a later hour's once its job's hold on the
    walk lapses (:func:`hold_chain`). Without them it hands a pass to the walk's pool; a pass already queued there
    makes the request redundant.

    Args:
        walk: The walk.
    """
    if not walk.is_due():
        logger.debug("Data migration not requested: it has no work", extra=core_logger.context(walk=walk.name))
        return
    platform = platform_runtime.get_active_platform()
    if core_config.settings.JOBS_ENABLED:
        with core_database.SessionLocal() as db:
            payload = walk.payload()
            platform_publisher.publish_committing(
                walk.requested_event,
                payload.model_dump(mode="json"),
                source=f"startup:{walk.name}",
                db=db,
                commit=db.commit,
                schema_version=payload.SCHEMA_VERSION,
                event_id=walk.request_id(platform.clock.now().astimezone(UTC)),
            )
        return
    try:
        walk.pool.submit(_run_pool_pass, walk, platform.storage, platform.isolation, platform.state, platform.lock)
    except core_local_pool.PoolFullError:
        logger.debug("Data migration: a pass is already queued", extra=core_logger.context(walk=walk.name))


def recurring_job(walk: Walk, request_walk: Callable[[], None], description: str) -> core_scheduler.ScheduledJob:
    """Return the hourly request of a walk: the net for a pass lost, dead-lettered or stopped by an outage.

    Args:
        walk: The walk.
        request_walk: The walk's request, as its module names it.
        description: What the job does, for the scheduler's log.

    Returns:
        The job to schedule, under a lock of its own: not the walk's, which the pass the request starts takes.
    """
    return core_scheduler.ScheduledJob(request_walk, 60, description, lock_name=f"{walk.name}_request")


def _chain_key(walk: Walk) -> str:
    return state_key(walk, "chain")


def hold_chain(walk: Walk, event_id: str, state: platform_providers.StateProvider) -> bool:
    """Return whether the job of a request is the one walking a data migration, taking the walk when nobody holds it.

    Every hourly request of a walk still due queues a job that continues itself until the walk ends, so without a
    single holder the jobs would add up, one more each hour. The job holding the walk renews it at every pass; any
    other ends at once. With the platform state out of reach the job walks: the walk's own lock still keeps two passes
    from overlapping.

    Args:
        walk: The walk.
        event_id: The request's event, which every pass and continuation of its job carries.
        state: The platform state provider the holder is kept in.

    Returns:
        True when this job walks; False when the job of another request does.
    """
    key, holder = _chain_key(walk), event_id.encode()
    try:
        return state.expire_if_equals(key, holder, CHAIN_LEASE_SECONDS) or state.set_if_absent(
            key, holder, CHAIN_LEASE_SECONDS
        )
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not read which job walks a data migration; this one walks it",
            exc_info=err,
            extra=core_logger.context(walk=walk.name, event_id=event_id),
        )
        return True


def _release_chain(walk: Walk, event_id: str, state: platform_providers.StateProvider) -> None:
    """Give up a walk the job of a request held, once it has ended, so the next request's job takes it at once.

    Args:
        walk: The walk.
        event_id: The request's event.
        state: The platform state provider the holder is kept in.
    """
    try:
        state.delete_if_equals(_chain_key(walk), event_id.encode())
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not give up the walk of a data migration; it lapses",
            exc_info=err,
            extra=core_logger.context(walk=walk.name, event_id=event_id),
        )


def handle_requested(walk: Walk, event: Event) -> None:
    """Durable handler: run one bounded pass of a walk; an exception makes the worker retry it.

    Only the job holding the walk runs a pass (:func:`hold_chain`); the job of any other request ends at once. A pass
    that spends its budget with work left ends with ``ContinueJob``, so the same job walks the rest. A busy dependency
    defers the job without spending an attempt; any other outage propagates, and the worker defers the job for as
    long as it lasts. A pass that finds the walk's lock held defers the job too, keeping the walk: the lock's holder
    may be a pass of this same job that the worker gave up on (past the job's longest run or its lease) while its
    thread still runs, and only this job continues the walk once that pass ends.

    Args:
        walk: The walk.
        event: The walk's request event.

    Raises:
        ContinueJob: When work is left.
        DeferJob: When a busy dependency stopped the pass, or another pass holds the walk's lock.
    """
    platform_event_versioning.parse_payload(walk.payload, event)
    platform = platform_runtime.get_active_platform()
    if not hold_chain(walk, event.event_id, platform.state):
        logger.debug(
            "Data migration request ended: the job of another request walks it",
            extra=core_logger.context(walk=walk.name),
        )
        return
    try:
        outcome = run_pass(
            walk,
            platform.storage,
            platform.isolation,
            platform.state,
            platform.lock,
            core_config.durable_pass_seconds(),
        )
    except Exception as err:
        if not migrations_outages.is_busy(err):
            raise
        raise DeferJob(
            platform.clock.now() + timedelta(seconds=_BUSY_RETRY_SECONDS),
            reason=f"{walk.name} stopped by a busy dependency: {type(err).__name__}",
        ) from err
    if outcome is PassOutcome.LOCK_HELD:
        raise DeferJob(
            platform.clock.now() + timedelta(seconds=_BUSY_RETRY_SECONDS),
            reason=f"{walk.name} lock held by another pass",
        )
    if outcome is PassOutcome.WORK_LEFT:
        raise ContinueJob(reason=f"{walk.name} pass finished with work left")
    _release_chain(walk, event.event_id, platform.state)


def register(walk: Walk, handler: Callable[[Event], None], registry: JobHandlerRegistry) -> None:
    """Register a walk's request handler as a durable job subscriber on the enrichment queue, for work nobody waits on.

    Args:
        walk: The walk.
        handler: The walk's request handler, as its module names it.
        registry: The durable-subscriber registry to register on.
    """
    registry.register(walk.requested_event, walk.subscriber_id, handler, queue=core_job_queues.ENRICHMENT)


def subscriber_net(walk: Walk) -> DurableSubscriberNet:
    """Return the reconciliation-net entry of a walk's requests, exempt because the hourly request replaces one lost.

    Args:
        walk: The walk.

    Returns:
        The entry.
    """
    return DurableSubscriberNet(
        walk.subscriber_id,
        None,
        exempt_reason=(
            "Every API start and an hourly scheduled job request the walk again while it has work, so a lost or "
            "dead-lettered request is replaced within the hour."
        ),
    )
