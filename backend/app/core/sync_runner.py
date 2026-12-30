"""The state machine of a provider sync that is accepted with 202 and runs elsewhere.

Strava and Garmin Connect queue their gear and health syncs and start their account links the same way: a
claim stops the same work being started twice, the work runs on a durable worker or an in-process pool, and
the state a client polls records where it is. The provider-specific parts (what the work is, which errors mean
"the provider refused", what to announce afterwards) stay with the provider and are passed in; the pools, the
claim, the durable job, the pass over a range that keeps its cursor, the redispatch of syncs a rate limit deferred, the
give-up rule and the bookkeeping live here so a fix to them is made once.
"""

import time
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from enum import StrEnum

import jasil.event_versioning as platform_event_versioning
import jasil.runtime as platform_runtime
from jasil.event_versioning import VersionedPayload
from jasil.events import Event
from jasil.jobs.registry import JobHandlerRegistry
from sqlalchemy.exc import SQLAlchemyError

import core.attempt_state as core_attempt_state
import core.config as core_config
import core.exceptions as core_exceptions
import core.job_status as core_job_status
import core.local_pool as core_local_pool
import core.logger as core_logger
import core.provider_rate_limit as core_provider_rate_limit

logger = core_logger.get_logger(__name__)

_Status = core_job_status.JobState

#: Link logins or account links one process runs at once, running or queued.
MAX_CONCURRENT_LINKS = 4

#: Syncs the in-process pool may hold, running or queued, when durable jobs are off.
MAX_PENDING_LOCAL_SYNCS = 50

#: Syncs the in-process pool runs at once. Small on purpose: syncs are provider round trips and compete with
#: the request threads.
LOCAL_SYNC_WORKERS = 2

#: The earliest day a sync range may start.
EARLIEST_SYNC_DATE = date(2000, 1, 1)

#: How many days before today a sync range of an account that may not import history in bulk may start, when nothing
#: limits how many days back the account sees detail.
LIMITED_SYNC_DAYS = 30

#: The ``error_code`` of a sync that kept meeting a rate limit without progress and was given up.
RATE_LIMITED_ERROR_CODE = "too_many_requests"

#: How many times in a row a sync may be deferred by a rate limit without progress before the next limit fails it
#: with ``RATE_LIMITED_ERROR_CODE``: about three hours of 15-minute cooldowns. Progress is a cursor that moved, so a
#: sync without a range is failed at the first limit after this many deferrals.
MAX_DEFERRALS_WITHOUT_PROGRESS = 12

#: Called once with the final state a sync was recorded in (``SUCCEEDED`` or ``FAILED``) and its ``error_code``,
#: ``None`` when it records none. It runs after the sync has ended, so it must not raise.
OnFinished = Callable[[_Status, str | None], None]


def sync_pool(name: str) -> core_local_pool.BoundedPool:
    """Build a provider's in-process sync pool, which runs its syncs when durable jobs are off.

    Args:
        name: The pool's thread-name prefix.

    Returns:
        The pool.
    """
    return core_local_pool.BoundedPool(name, workers=LOCAL_SYNC_WORKERS, max_pending=MAX_PENDING_LOCAL_SYNCS)


def link_pool(name: str) -> core_local_pool.BoundedPool:
    """Build a provider's link pool, which runs account links off the request threadpool.

    A link past its capacity is refused rather than queued: a link holds what the user just handed over (a
    password, a one-time code) only in this process's memory, so it is never a durable job and never waits.

    Args:
        name: The pool's thread-name prefix.

    Returns:
        The pool.
    """
    return core_local_pool.BoundedPool(name, workers=MAX_CONCURRENT_LINKS, max_pending=MAX_CONCURRENT_LINKS)


def earliest_day(today: date, *, history_allowed: bool, detail_days: int | None) -> date:
    """Return the first day a user's range may start on.

    Args:
        today: The user's current calendar date.
        history_allowed: Whether the range may start as early as ``EARLIEST_SYNC_DATE``, whatever ``detail_days`` is.
        detail_days: How many days before today the range may start otherwise; ``None`` for ``LIMITED_SYNC_DAYS``.

    Returns:
        The day.
    """
    if history_allowed:
        return EARLIEST_SYNC_DATE
    return max(EARLIEST_SYNC_DATE, today - timedelta(days=LIMITED_SYNC_DAYS if detail_days is None else detail_days))


def validate_range(
    start_date: date, end_date: date, today: date, *, history_allowed: bool, detail_days: int | None
) -> None:
    """Refuse a range that ends in the future or starts too early.

    The caller has already refused a range whose start is after its end.

    Args:
        start_date: First day of the range.
        end_date: Last day of the range.
        today: The user's current calendar date.
        history_allowed: Whether the range may start as early as ``EARLIEST_SYNC_DATE``, whatever ``detail_days`` is.
        detail_days: How many days before today the range may start otherwise; ``None`` for ``LIMITED_SYNC_DAYS``.

    Raises:
        InvalidInputError: When ``end_date`` is in the future or ``start_date`` is before the earliest day allowed.
    """
    earliest = earliest_day(today, history_allowed=history_allowed, detail_days=detail_days)
    if end_date > today:
        raise core_exceptions.InvalidInputError("end_date must not be in the future")
    if start_date < earliest:
        raise core_exceptions.InvalidInputError(f"start_date must not be before {earliest.isoformat()}")


def pass_deadline() -> float:
    """Return when a pass of long work must stop and hand over to the next pass of the same job.

    Returns:
        A ``time.monotonic()`` instant ``core.config.durable_pass_seconds()`` away, so a pass ends before its job
        lease does and the next pass of the same job continues the work.
    """
    return time.monotonic() + core_config.durable_pass_seconds()


def deferrals_exhausted(deferrals_without_progress: int) -> bool:
    """Return whether a rate-limited sync is given up instead of deferred again.

    The one give-up rule of every deferred sync, whether its cursor lives in the shared state or on a job row.

    Args:
        deferrals_without_progress: How many times in a row it was already deferred without progress.

    Returns:
        True once that count reached ``MAX_DEFERRALS_WITHOUT_PROGRESS``.
    """
    return deferrals_without_progress >= MAX_DEFERRALS_WITHOUT_PROGRESS


class SyncOverError(Exception):
    """The sync was called off, or a newer one superseded it, while a pass of it was running."""


def ensure_not_over(
    states: core_attempt_state.SyncStateStore, user_id: uuid.UUID, kind: str, job_id: uuid.UUID
) -> None:
    """Stop a pass whose sync was called off or superseded since it started.

    A pass calls it before it stores what it fetched. :func:`run_recorded` ends the pass on the error.

    Args:
        states: Shared store of the sync's state.
        user_id: The user being synced.
        kind: What the sync does.
        job_id: The job the caller is running.

    Raises:
        SyncOverError: When the sync is over.
        StateUnavailableError: When the sync's state cannot be read.
    """
    if states.is_over(user_id, kind, job_id=job_id):
        raise SyncOverError


class SyncOutcome(StrEnum):
    """How one pass of a sync's work ended.

    Attributes:
        SYNCED: The sync finished and did something.
        NOTHING: The sync finished with nothing done, such as an account that is not linked.
        MORE_LEFT: The pass stopped at its budget with work left; the same job runs the next pass.
    """

    SYNCED = "synced"
    NOTHING = "nothing"
    MORE_LEFT = "more_left"

    @classmethod
    def of(cls, did_something: bool) -> SyncOutcome:
        """Return the outcome of a sync that ran to its end.

        Args:
            did_something: Whether the sync did anything.

        Returns:
            ``SYNCED`` when it did, ``NOTHING`` when it did not.
        """
        return cls.SYNCED if did_something else cls.NOTHING


def run_recorded(
    states: core_attempt_state.SyncStateStore,
    user_id: uuid.UUID,
    kind: str,
    job_id: uuid.UUID,
    work: Callable[[], SyncOutcome],
    *,
    will_retry: bool,
    refusals: tuple[type[Exception], ...] = (),
    defers: tuple[type[core_exceptions.TooManyRequestsError], ...] = (),
    on_finished: OnFinished | None = None,
) -> SyncOutcome | None:
    """Run one pass of a queued sync's work and record how it ended. Blocking; call it from a worker.

    A sync that a newer sync of the same kind superseded does not run, as it would run beside it, and neither does a
    job delivered again after it finished, which would overwrite its final state. One whose state expired still runs:
    what it was asked to do still holds. Its status is not recorded unless the work restores its state, as a ranged
    one does (:func:`ranged_pass`). A pass that stops with work left stays ``RUNNING`` with its claim held, for the
    next pass of the same job. A pass that starts takes the job off the feature's deferred list, since a sync that runs
    no longer waits; a deferral in the same pass lists it again. So the list holds a sync only while it waits.

    A rate limit in ``defers`` leaves the sync ``QUEUED`` with its claim held until the limit clears, listed for
    the feature's redispatch, and is not raised; once ``deferrals_exhausted`` says it was deferred too often without
    moving its cursor it is ``FAILED`` with ``RATE_LIMITED_ERROR_CODE`` instead. ``defers`` is checked before
    ``refusals``. A provider refusal (``refusals``) is recorded as failed and not raised, because a retry
    would meet the same answer. Any other error leaves the sync ``QUEUED`` with its claim held when a durable worker
    will run it again, since releasing the claim would let a second sync start beside the retry; with nothing to
    retry it, the sync is ``FAILED`` and the claim is released. The error is raised either way.

    A pass whose sync was called off or superseded while it ran (``SyncOverError``) ends there, with nothing recorded
    or reported: whoever ended the sync did both.

    ``on_finished`` is called once after a final state is recorded: when the work ran to its end, the provider
    refused it, a rate limit gave it up or an error that nothing retries failed it. It is not called for a sync
    a newer one superseded, a job delivered again after it finished, a pass with work left, a deferral or an error a
    worker retries. It runs after the sync has ended and a retry would find it finished, so it must handle its own
    failures and not raise.

    Args:
        states: Shared store of the sync's state.
        user_id: The user being synced.
        kind: What the sync does.
        job_id: The job the caller is running; a sync that a newer one superseded records nothing.
        work: One pass of the sync; returns how it ended.
        will_retry: Whether a durable worker runs this again if it raises.
        refusals: Errors that mean the provider refused the sync.
        defers: Rate limits that defer the sync until they clear instead of failing it.
        on_finished: Called with the final state and its ``error_code`` once the sync has ended.

    Returns:
        How the pass ended, or None when the sync did not run (superseded or already finished), was called off, was
        refused or was deferred.

    Raises:
        StateUnavailableError: When the sync's state cannot be read, it cannot be taken off the deferred list (before
            the work runs), or a deferral cannot be recorded.
        Exception: Whatever the work raised other than a refusal or a deferral, after the state was recorded.
    """
    own = states.get(user_id, kind, job_id=job_id)
    if own is not None and own.status in core_job_status.TERMINAL_STATES:
        logger.info(
            "A sync that already finished was not run again",
            extra=core_logger.context(user_id=user_id, kind=kind, job_id=job_id),
        )
        return None
    if own is None and states.get(user_id, kind) is not None:
        logger.info("A sync a newer one superseded was not run", extra=core_logger.context(user_id=user_id, kind=kind))
        return None
    states.set_status(user_id, kind, _Status.RUNNING, job_id=job_id)
    # A sync that runs no longer waits: off the deferred list, so the redispatch never queues it beside this run or
    # the worker's retry of it. After the RUNNING write, so an entry a failed removal leaves is one it drops.
    states.remove_deferred(user_id, kind, job_id=job_id)
    try:
        outcome = work()
    except SyncOverError:
        logger.info(
            "A sync that was called off stopped while it ran",
            extra=core_logger.context(user_id=user_id, kind=kind, job_id=job_id),
        )
        return None
    except defers as err:
        _defer(states, user_id, kind, job_id, err, on_finished)
        return None
    except refusals:
        logger.warning("The provider refused the sync", extra=core_logger.context(user_id=user_id, kind=kind))
        states.set_status(user_id, kind, _Status.FAILED, job_id=job_id)
        _finished(on_finished, _Status.FAILED, None)
        return None
    except Exception:
        final = _Status.QUEUED if will_retry else _Status.FAILED
        states.set_status(user_id, kind, final, job_id=job_id)
        if not will_retry:
            _finished(on_finished, final, None)
        raise
    if outcome is not SyncOutcome.MORE_LEFT:
        final = _Status.SUCCEEDED if outcome is SyncOutcome.SYNCED else _Status.FAILED
        states.set_status(user_id, kind, final, job_id=job_id)
        _finished(on_finished, final, None)
    return outcome


def _finished(on_finished: OnFinished | None, status: _Status, error_code: str | None) -> None:
    """Tell the caller a sync ended in a final state.

    Args:
        on_finished: The caller's hook, if it gave one.
        status: The final state the sync was recorded in.
        error_code: The reason recorded with it, or ``None``.
    """
    if on_finished is not None:
        on_finished(status, error_code)


def _defer(
    states: core_attempt_state.SyncStateStore,
    user_id: uuid.UUID,
    kind: str,
    job_id: uuid.UUID,
    err: core_exceptions.TooManyRequestsError,
    on_finished: OnFinished | None,
) -> None:
    """Defer a rate-limited sync until the limit clears, or fail it once it was deferred too often without progress.

    Args:
        states: Shared store of the sync's state.
        user_id: The user being synced.
        kind: What the sync does.
        job_id: The job the caller is running.
        err: The rate limit, carrying when it clears when the provider said.
        on_finished: Called when the sync is given up.

    Raises:
        StateUnavailableError: When the state cannot be read or the deferral cannot be recorded.
    """
    state = states.get(user_id, kind, job_id=job_id)
    if state is None:
        return
    if deferrals_exhausted(state.deferrals_without_progress):
        logger.warning(
            "A sync kept meeting a rate limit without progress and was failed",
            extra=core_logger.context(user_id=user_id, kind=kind, deferrals=state.deferrals_without_progress),
        )
        states.set_status(user_id, kind, _Status.FAILED, job_id=job_id, error_code=RATE_LIMITED_ERROR_CODE)
        _finished(on_finished, _Status.FAILED, RATE_LIMITED_ERROR_CODE)
        return
    now = platform_runtime.get_active_platform().clock.now()
    retry_at = err.retry_at or now + timedelta(seconds=core_provider_rate_limit.UNREADABLE_EXPIRY_SECONDS)
    logger.info("A rate-limited sync was deferred", extra=core_logger.context(user_id=user_id, kind=kind))
    states.defer(user_id, kind, job_id=job_id, retry_at=retry_at, now=now)


def hand_over_next_pass(
    states: core_attempt_state.SyncStateStore, user_id: uuid.UUID, kind: str, job_id: uuid.UUID
) -> None:
    """Leave the next pass of a ranged sync to the feature's redispatch, for a pool that has no room for it now.

    The sync waits ``QUEUED`` with its claim and cursor held, listed as due now: a deferral that counts as none and
    shows no wait, as it waits for no rate limit. The next redispatch queues it again from its cursor, so the thread
    that ran this pass is free for the syncs queued behind it.

    Args:
        states: Shared store of the sync's state.
        user_id: The user being synced.
        kind: What the sync does.
        job_id: The job whose pass stopped with work left.

    Raises:
        StateUnavailableError: When the hand-over cannot be recorded.
    """
    now = platform_runtime.get_active_platform().clock.now()
    states.defer(user_id, kind, job_id=job_id, retry_at=None, now=now, counted=False)


#: One pass over a ranged sync's days: called with the first day still to fetch, the last day of the range and the
#: checkpoint to hand ``core.sync_range.walk_days``; returns how the pass ended.
RangedRun = Callable[[date, date, Callable[[date, bool], None]], SyncOutcome]


def ranged_pass(
    states: core_attempt_state.SyncStateStore,
    user_id: uuid.UUID,
    kind: str,
    job_id: uuid.UUID,
    run: RangedRun,
    *,
    start_date: date,
    end_date: date,
) -> SyncOutcome:
    """Run one pass of a ranged sync from where its last pass stopped.

    The range and the cursor are read from the sync's state. ``run`` opens what the provider needs for the whole pass
    (its client and session) and walks the days with ``core.sync_range.walk_days``, handing it the checkpoint given
    here, which records the next day to fetch as the sync's cursor while it stays ``RUNNING``. A pass that stops at
    its deadline or on a rate limit therefore resumes at the first chunk not yet fetched, and a cursor that moved
    restarts the deferral count.

    A pass whose state expired while it waited in a queue takes the sync's claim back as the same job and restores
    its state, ``RUNNING``, from the range it was queued with (``start_date``, ``end_date``); its cursor is lost, so
    it starts again at the first day, and refetching the days already stored rewrites the same records. When another
    sync of the kind holds the claim or has a state recorded, this one was superseded: it does nothing and ``run`` is
    not called, and neither is it for a state that holds no range.

    Args:
        states: Shared store of the sync's state.
        user_id: The user being synced.
        kind: What the sync does.
        job_id: The job the caller is running, whose state holds the range and the cursor.
        run: The provider's pass over the days.
        start_date: First day of the range the sync was queued with, for a state that has to be restored.
        end_date: Last day of that range, inclusive.

    Returns:
        How ``run`` ended, or ``NOTHING`` when a newer sync superseded this one or there is no range to fetch.

    Raises:
        StateUnavailableError: When the sync's state cannot be read or restored.
        Exception: Whatever ``run`` raised, a rate limit included, with the last checkpoint kept.
    """
    state = states.get(user_id, kind, job_id=job_id)
    if state is None:
        state = states.restore(user_id, kind, job_id=job_id, start_date=start_date, end_date=end_date)
        if state is None:
            logger.info(
                "A ranged sync whose state expired was superseded and does nothing",
                extra=core_logger.context(user_id=user_id, kind=kind, job_id=job_id),
            )
            return SyncOutcome.NOTHING
        logger.info(
            "A ranged sync whose state expired starts again at the first day of its range",
            extra=core_logger.context(user_id=user_id, kind=kind, job_id=job_id),
        )
    if state.start_date is None or state.end_date is None:
        logger.warning("A ranged sync has no range to fetch", extra=core_logger.context(user_id=user_id, kind=kind))
        return SyncOutcome.NOTHING

    def checkpoint(cursor: date, _pass_ends: bool) -> None:
        """Record the first day still to fetch as the sync's cursor.

        Args:
            cursor: The first day still to fetch.
            _pass_ends: Whether the pass stops after this chunk; the claim stays held either way, since the next
                pass of the same job continues.
        """
        states.set_status(user_id, kind, _Status.RUNNING, job_id=job_id, cursor=cursor)

    return run(state.cursor or state.start_date, state.end_date, checkpoint)


def start_claimed(
    claim: Callable[[], core_job_status.JobRef],
    start: Callable[[core_job_status.JobRef], object],
    release: Callable[[core_job_status.JobRef], None],
) -> core_job_status.JobRef:
    """Take a claim and start the work it guards, giving the claim back when the work never started.

    Args:
        claim: Takes the claim and returns the new job; raises when the work is already pending.
        start: Hands the work to a worker or a pool; called with the new job, which the work records against.
        release: Gives the claim back; called with the new job.

    Returns:
        The started job's reference.

    Raises:
        JobAlreadyRunningError: When the claim is already taken.
    """
    job = claim()
    try:
        start(job)
    except BaseException:
        # The work never started, so nothing else would release its claim.
        release(job)
        raise
    return job


def queue_sync(
    states: core_attempt_state.SyncStateStore,
    user_id: uuid.UUID,
    kind: str,
    label: str,
    *,
    durable: bool,
    publish: Callable[[core_job_status.JobRef], None],
    submit: Callable[[core_job_status.JobRef], object],
    start_date: date | None = None,
    end_date: date | None = None,
) -> core_job_status.JobRef:
    """Claim a sync and hand it to a durable worker, or to the in-process pool without durable jobs.

    Args:
        states: Shared store of the sync's state.
        user_id: The user to sync.
        kind: What the sync does.
        label: The provider's name, for messages.
        durable: Whether a durable worker takes the sync.
        publish: Stages the work for a durable worker; called with the claimed job.
        submit: Submits the work to the in-process pool; called with the claimed job.
        start_date: First day of the range, for a sync that covers one; recorded in its state.
        end_date: Last day of the range, inclusive, for a sync that covers one; recorded in its state.

    Returns:
        The queued sync's job reference.

    Raises:
        JobAlreadyRunningError: When a sync of this kind is already pending for the user.
    """
    return start_claimed(
        lambda: states.begin(
            user_id,
            kind,
            conflict=f"A {label} {kind} sync is already in progress",
            start_date=start_date,
            end_date=end_date,
        ),
        publish if durable else submit,
        lambda job: states.set_status(user_id, kind, _Status.FAILED, job_id=job.id),
    )


def close_dead_lettered(
    states: core_attempt_state.SyncStateStore,
    user_id: uuid.UUID,
    kind: str,
    job_id: uuid.UUID,
    label: str,
    *,
    on_finished: OnFinished | None = None,
) -> None:
    """Close a sync the runner gave up on, so the user can queue another.

    Runs however the last attempt ended, including a lease that expired or a worker that died. A sync that
    already finished, or whose state has expired, is left as it is, and so is a newer sync that took its claim.
    ``on_finished`` is called only when this call closed a pending sync, with ``FAILED`` and no error code.

    Args:
        states: Shared store of the sync's state.
        user_id: The user whose sync was dead-lettered.
        kind: What the sync did.
        job_id: The job the runner gave up on.
        label: The provider's name, for the log.
        on_finished: Called once the pending sync is closed; it must not raise.
    """
    if states.close_pending(user_id, kind, job_id=job_id):
        logger.error(
            "A <label> sync was dead-lettered", extra=core_logger.context(label=label, user_id=user_id, kind=kind)
        )
        _finished(on_finished, _Status.FAILED, None)


#: Hands an already claimed, due sync to a worker again, or to the in-process pool without durable jobs, as the same
#: job: called with the user, the job and the state it was deferred with. It must not wait for a pool slot, and
#: raises ``PoolFullError`` when the pool is full or ``SQLAlchemyError`` when the event cannot be staged.
Requeue = Callable[[uuid.UUID, uuid.UUID, core_attempt_state.SyncState], None]


def redispatch_deferred(
    states: core_attempt_state.SyncStateStore,
    kind: str,
    label: str,
    now: datetime,
    requeue: Requeue,
    *,
    ranged: bool,
) -> int:
    """Queue again the syncs of a kind whose rate limit has cleared, from where they stopped.

    The list also holds the passes a full in-process pool handed over (:func:`hand_over_next_pass`), due at once.
    Each due sync has its wait ended, announced so its client drops it, is taken off the list and handed to
    ``requeue`` as the same job. One that a second delivery of its job started or deferred again meanwhile is left to
    that run. A sync that could not be queued (a full pool, a failed publish) keeps its wait, if it had one, and its
    place in the list, uncounted, for the next pass. A pass that starts takes its job off the list
    (:func:`run_recorded`), so an entry is a sync that waits; one whose state is gone, that is no longer queued (a
    removal at a pass's start failed, or it finished), or, for a ``ranged`` kind, that holds no range, is taken off
    the list.

    Args:
        states: Shared store of the syncs' state.
        kind: What the syncs do.
        label: The provider's name, for the log.
        now: The current time on the platform clock, which says which syncs are due.
        requeue: Hands one due sync to a worker or the pool again.
        ranged: Whether the kind covers a range, so a sync without one cannot run again.

    Returns:
        The number of syncs queued again.

    Raises:
        StateUnavailableError: When the list of deferred syncs cannot be read.
    """
    queued = 0
    for user_id, job_id, due_at in states.list_deferred(kind):
        if due_at > now:
            continue
        state = states.get(user_id, kind, job_id=job_id)
        if (
            state is None
            or state.status != _Status.QUEUED
            or (ranged and (state.start_date is None or state.end_date is None))
        ):
            states.remove_deferred(user_id, kind, job_id=job_id)
            continue
        if not states.end_wait(user_id, kind, job_id=job_id, waiting=state):
            continue
        # Off the list before the requeue: a worker that takes the sync at once and is deferred again lists it anew.
        states.remove_deferred(user_id, kind, job_id=job_id)
        try:
            requeue(user_id, job_id, state)
        except (core_local_pool.PoolFullError, SQLAlchemyError) as err:
            logger.warning(
                "A deferred <label> sync could not be queued again; it waits for the next pass",
                exc_info=err,
                extra=core_logger.context(label=label, user_id=user_id, kind=kind, job_id=job_id),
            )
            states.defer(user_id, kind, job_id=job_id, retry_at=state.retry_at, now=now, counted=False)
            continue
        queued += 1
    if queued:
        logger.info(
            "Deferred <label> syncs queued again", extra=core_logger.context(label=label, kind=kind, count=queued)
        )
    return queued


def register_sync_job[PayloadT: VersionedPayload](
    registry: JobHandlerRegistry,
    event_type: str,
    subscriber_id: str,
    payload_type: type[PayloadT],
    *,
    run: Callable[[PayloadT, bool], None],
    close: Callable[[PayloadT], None],
) -> None:
    """Register a provider's queued sync as a durable job, with the dead-letter hook that closes it.

    Args:
        registry: The durable-handler registry to register on.
        event_type: The event that requests the sync.
        subscriber_id: The durable subscriber's stable id.
        payload_type: The event's payload model.
        run: Runs the sync; called with the payload and whether a durable worker runs it again if it raises.
        close: Closes a sync the runner gave up on; called with the payload.
    """

    def handle(event: Event) -> None:
        """Run one queued sync.

        Args:
            event: The event that requested it.
        """
        run(platform_event_versioning.parse_payload(payload_type, event), not event.is_last_attempt)
        logger.debug("A sync job finished", extra=core_logger.context(subscriber_id=subscriber_id))

    def on_dead_letter(event: Event, error: str | None) -> None:
        """Close a sync the runner gave up on.

        Args:
            event: The event that requested it.
            error: What the runner recorded, which the sync's own log line already carries.
        """
        close(platform_event_versioning.parse_payload(payload_type, event))

    registry.register(event_type, subscriber_id, handle, on_dead_letter=on_dead_letter)
