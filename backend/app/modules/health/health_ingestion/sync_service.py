"""Queue and run the health syncs of every registered provider, so they never run on an API thread.

On the durable profile (``JOBS_ENABLED``) a request stages a ``health.sync_requested`` event and a worker runs it,
surviving a restart. Otherwise the same body runs on a small in-process pool that is not the request threadpool. Either
way the sync is recorded in the shared sync state, which the client polls and which stops a user queueing it twice.
"""

import functools
import uuid
from collections.abc import Callable
from datetime import date, timedelta

import jasil.providers as platform_providers
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import core.attempt_state as core_attempt_state
import core.config as core_config
import core.database as core_database
import core.exceptions as core_exceptions
import core.job_status as core_job_status
import core.local_pool as core_local_pool
import core.logger as core_logger
import core.pagination as core_pagination
import core.sync_range as core_sync_range
import core.sync_runner as core_sync_runner
import modules.health.health_data_sources.integration_service as health_data_sources_integration
import modules.health.health_ingestion.constants as health_ingestion_constants
import modules.health.health_ingestion.contracts as health_ingestion_contracts
import modules.health.health_ingestion.event_publishers as health_ingestion_event_publishers
import modules.health.health_ingestion.events as health_ingestion_events
import modules.health.health_ingestion.provider_registry as health_ingestion_provider_registry
import modules.health.health_ingestion.schema as health_ingestion_schema
import modules.health.health_ingestion.service as health_ingestion_service
import modules.health.health_ingestion.sync_state_store as health_ingestion_sync_state_store
import modules.notifications.integration_service as notifications_integration
import modules.users.users.integration_service as users_integration
import modules.websocket.constants as websocket_constants
import modules.websocket.integration_service as websocket_integration

logger = core_logger.get_logger(__name__)

_sync_pool = core_sync_runner.sync_pool("health-sync")

_USERS_PAGE_SIZE = 100

_Payload = health_ingestion_events.HealthSyncRequestedPayload
_States = health_ingestion_sync_state_store.HealthSyncStateStore


def shutdown_sync_pool(*, wait: bool = False) -> None:
    """Stop accepting syncs and release the pool threads.

    Args:
        wait: Whether to wait for syncs still running.
    """
    _sync_pool.shutdown(wait=wait)


def _kind(payload: _Payload) -> str:
    return health_ingestion_sync_state_store.sync_kind(payload.provider, recent=payload.recent)


def _notify_range_finished(
    provider: str,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    states: _States,
    status: core_job_status.JobState,
    error_code: str | None,
) -> None:
    """Tell the user a range sync ended, with the days they asked for.

    Best effort: the sync has already ended and its outcome is recorded, so a notification that cannot be stored
    is logged and dropped. Raising would leave a worker retrying a sync that finished. The days are read from the
    sync's state, which a pass whose state expired restored before it ran; a sync that a newer one superseded has none
    and sends nothing.

    Args:
        provider: The provider that was synced.
        user_id: The user who was synced.
        job_id: The sync that ended.
        states: Shared store of the sync's state.
        status: The final state it was recorded in.
        error_code: The reason recorded with it, or ``None``.
    """
    try:
        state = states.get(user_id, health_ingestion_sync_state_store.sync_kind(provider, recent=False), job_id=job_id)
        if state is None or state.start_date is None or state.end_date is None:
            logger.debug(
                "A health sync that ended has no range to report",
                extra=core_logger.context(user_id=user_id, job_id=job_id),
            )
            return
        with core_database.SessionLocal() as db:
            notification, ws_message = notifications_integration.create_provider_sync_finished_notification(
                user_id,
                db,
                provider=provider,
                data="health",
                start_date=state.start_date,
                end_date=state.end_date,
                outcome="succeeded" if status == core_job_status.JobState.SUCCEEDED else "failed",
                error_code=error_code,
            )
            db.commit()
    except (SQLAlchemyError, core_attempt_state.StateUnavailableError) as err:
        logger.warning(
            "Could not notify a user that their health sync ended",
            exc_info=err,
            extra=core_logger.context(user_id=user_id, job_id=job_id),
        )
        return
    notifications_integration.push_notification(user_id, notification, ws_message)


def _on_finished(payload: _Payload, states: _States) -> core_sync_runner.OnFinished | None:
    """Return what to call when a sync ends: the notification for a range, nothing for the scheduled pull."""
    if payload.recent:
        return None
    return functools.partial(_notify_range_finished, payload.provider, payload.user_id, payload.job_id, states)


def _sync_window(
    provider: health_ingestion_contracts.HealthProvider,
    fetch_window: health_ingestion_contracts.FetchWindow,
    user_id: uuid.UUID,
    first_day: date,
    last_day: date,
    ensure_not_over: Callable[[], None],
) -> None:
    """Fetch one window from a provider and store each batch of it in a short transaction of its own.

    No database session is open while the provider is being called. A batch fetched for a sync that has been called off
    since is not stored: the user may have linked another account.

    Args:
        provider: The provider.
        fetch_window: Fetches a window from the user's open account.
        user_id: The records' owner.
        first_day: First day of the window.
        last_day: Last day of the window, inclusive.
        ensure_not_over: Raises when the sync has been called off.

    Raises:
        HealthAccountUnavailableError: When the provider rejects the account.
        SyncOverError: When the sync was called off.
        TooManyRequestsError: When the provider rate limits the account.
    """
    counts = dict.fromkeys(("sleep", "steps", "weight", "water"), 0)
    for batch in fetch_window(first_day, last_day):
        if batch.is_empty():
            continue
        ensure_not_over()
        with core_database.SessionLocal() as db:
            data_source = health_data_sources_integration.ensure_provider_source(user_id, provider.name, db)
            health_ingestion_service.store_batch(user_id, data_source, batch, db, fill=False)
            db.commit()
        for kind in counts:
            counts[kind] += len(getattr(batch, kind))
    logger.info(
        "Health window synced",
        extra=core_logger.context(
            counts, user_id=user_id, provider=provider.name, start_date=first_day, end_date=last_day
        ),
    )


def _sync_days(
    provider: health_ingestion_contracts.HealthProvider,
    user_id: uuid.UUID,
    first_day: date,
    last_day: date,
    ensure_not_over: Callable[[], None],
    *,
    deadline: float | None,
    on_chunk: Callable[[date, bool], None] | None = None,
) -> core_sync_runner.SyncOutcome:
    """Fetch and store a user's health data for whole days, one window of the provider at a time, from one open account.

    Args:
        provider: The provider.
        user_id: The user to sync.
        first_day: First day to fetch.
        last_day: Last day to fetch, inclusive.
        ensure_not_over: Raises when the sync has been called off.
        deadline: The ``time.monotonic()`` instant after which no further window starts, or ``None`` to fetch all.
        on_chunk: Called after each window but the last with the first day still to fetch and whether the pass ends.

    Returns:
        ``SYNCED`` when every window was fetched, ``MORE_LEFT`` when the deadline passed with windows left,
        ``NOTHING`` when the account is not linked or was rejected.

    Raises:
        SyncOverError: When the sync was called off.
        TooManyRequestsError: When the provider rate limits the account, carrying when the limit clears.
    """
    try:
        with provider.open_account(user_id) as fetch_window:
            resume_at = core_sync_range.walk_days(
                first_day,
                last_day,
                provider.window,
                lambda chunk_first, chunk_last: _sync_window(
                    provider, fetch_window, user_id, chunk_first, chunk_last, ensure_not_over
                ),
                on_chunk=on_chunk,
                deadline=deadline,
            )
    except health_ingestion_contracts.HealthAccountUnavailableError:
        return core_sync_runner.SyncOutcome.NOTHING
    return core_sync_runner.SyncOutcome.SYNCED if resume_at is None else core_sync_runner.SyncOutcome.MORE_LEFT


def run_sync(payload: _Payload, states: _States, *, will_retry: bool = False) -> core_sync_runner.SyncOutcome | None:
    """Run one pass of a queued sync and record its outcome. Blocking; call it from a worker, never a request.

    A sync whose account is not linked or was rejected is recorded as failed and not raised: a retry would meet the
    same answer. So is the scheduled pull that meets a rate limit, as the next one reads the same days. A range sync
    that meets one is deferred instead, and the redispatch queues it again from its cursor once the limit clears.

    A range sync stops after the window that passes its pass budget, still running, and the caller continues the same
    job: a durable worker as a continuation, the in-process pool as a next pass at the back of its queue, so a long
    range never holds a worker from the syncs queued behind it.

    A sync that is called off while it runs, as a new link of the provider does, stores nothing more.

    Args:
        payload: What to sync.
        states: Shared store of the sync's state.
        will_retry: Whether a durable worker runs this again if it raises.

    Returns:
        How the pass ended, or None when the sync did not run, was called off, was refused or was deferred.

    Raises:
        Exception: Whatever the sync raised, after recording its state, so a durable worker retries it.
    """
    kind = _kind(payload)
    ensure_not_over = functools.partial(core_sync_runner.ensure_not_over, states, payload.user_id, kind, payload.job_id)

    def work() -> core_sync_runner.SyncOutcome:
        """Fetch the recent days, or the next windows of the range.

        Returns:
            How the pass ended.
        """
        provider = health_ingestion_provider_registry.get(payload.provider)
        if provider is None:
            logger.error(
                "A health sync names a provider that is not registered",
                extra=core_logger.context(user_id=payload.user_id, provider=payload.provider),
            )
            return core_sync_runner.SyncOutcome.NOTHING
        if payload.recent:
            return _sync_days(
                provider, payload.user_id, payload.start_date, payload.end_date, ensure_not_over, deadline=None
            )
        deadline = core_sync_runner.pass_deadline()
        return core_sync_runner.ranged_pass(
            states,
            payload.user_id,
            kind,
            payload.job_id,
            lambda first_day, last_day, on_chunk: _sync_days(
                provider, payload.user_id, first_day, last_day, ensure_not_over, deadline=deadline, on_chunk=on_chunk
            ),
            start_date=payload.start_date,
            end_date=payload.end_date,
        )

    outcome = core_sync_runner.run_recorded(
        states,
        payload.user_id,
        kind,
        payload.job_id,
        work,
        will_retry=will_retry,
        refusals=(core_exceptions.TooManyRequestsError,),
        defers=() if payload.recent else (core_exceptions.TooManyRequestsError,),
        on_finished=_on_finished(payload, states),
    )
    if outcome is core_sync_runner.SyncOutcome.SYNCED:
        # Best effort: the synced rows are already committed, so a lost hint only delays the refresh.
        websocket_integration.push_to_user(payload.user_id, {"message": websocket_constants.HEALTH_CHANGED_MESSAGE})
    return outcome


def _run_on_pool(payload: _Payload, states: _States) -> None:
    """Run a sync on the in-process pool, handing a range sync's next pass to the back of the pool's queue.

    A full pool cannot take that pass, so it is handed to the redispatch (:func:`core.sync_runner.hand_over_next_pass`)
    and this thread is freed. A pool that is shutting down takes none, and the sync is lost with the process, as every
    queued sync is.

    Args:
        payload: What to run.
        states: Shared store of the sync's state.

    Raises:
        StateUnavailableError: When the hand-over of the next pass to the redispatch cannot be recorded.
    """
    if run_sync(payload, states) is not core_sync_runner.SyncOutcome.MORE_LEFT:
        return
    try:
        if _sync_pool.submit_if_running(_run_on_pool, payload, states) is None:
            logger.debug(
                "The sync pool is shutting down, so a health range sync stops at its pass",
                extra=core_logger.context(user_id=payload.user_id, job_id=payload.job_id),
            )
    except core_local_pool.PoolFullError:
        logger.info(
            "The sync pool is full, so the next pass of a health range sync waits for the redispatch",
            extra=core_logger.context(user_id=payload.user_id, job_id=payload.job_id),
        )
        core_sync_runner.hand_over_next_pass(states, payload.user_id, _kind(payload), payload.job_id)


def close_dead_lettered_sync(payload: _Payload, states: _States) -> None:
    """Close a sync the runner gave up on, so the user can queue another; the user of a range sync is told it failed.

    Args:
        payload: What was to be synced.
        states: Shared store of the sync's state.
    """
    core_sync_runner.close_dead_lettered(
        states,
        payload.user_id,
        _kind(payload),
        payload.job_id,
        payload.provider,
        on_finished=_on_finished(payload, states),
    )


def _queue(
    provider: str,
    user_id: uuid.UUID,
    start_date: date,
    end_date: date,
    states: _States,
    db: Session,
    *,
    source: str,
    recent: bool = False,
    wait_seconds: float = 0,
) -> health_ingestion_schema.HealthSyncStatus:
    """Hand a sync to a worker, or to the in-process pool without durable jobs.

    Args:
        provider: The provider to sync from.
        user_id: The user to sync.
        start_date: First day to fetch; a range sync also records it in its state, which its passes read.
        end_date: Last day to fetch, recorded like ``start_date``.
        states: Shared store of the sync's state.
        db: Database session.
        source: Who asked for the sync, as recorded on the event.
        recent: Whether it is the scheduled pull of the recent days.
        wait_seconds: How long to wait for a pool slot when the pool is full.

    Returns:
        The sync's initial status.

    Raises:
        JobAlreadyRunningError: When a sync of this kind is already pending for the user.
        PoolFullError: When the in-process pool is still full after the wait.
    """

    def payload(job: core_job_status.JobRef) -> _Payload:
        """Describe the sync to the one that runs it."""
        return _Payload(
            user_id=user_id,
            job_id=job.id,
            provider=provider,
            recent=recent,
            start_date=start_date,
            end_date=end_date,
        )

    def start(job: core_job_status.JobRef) -> None:
        """Hand the claimed sync to a worker, or to the pool."""
        if core_config.settings.JOBS_ENABLED:
            health_ingestion_event_publishers.publish_sync_requested(payload(job), db, source=source)
        else:
            _sync_pool.submit_waiting(wait_seconds, _run_on_pool, payload(job), states)

    kind = health_ingestion_sync_state_store.sync_kind(provider, recent=recent)
    state = core_attempt_state.SyncState(
        status=core_job_status.JobState.QUEUED,
        start_date=None if recent else start_date,
        end_date=None if recent else end_date,
    )
    job = core_sync_runner.start_claimed(
        lambda: states.begin(
            user_id,
            kind,
            conflict="A health sync of this provider is already in progress",
            start_date=state.start_date,
            end_date=state.end_date,
        ),
        start,
        lambda job: states.set_status(user_id, kind, core_job_status.JobState.FAILED, job_id=job.id),
    )
    logger.info(
        "Health sync queued",
        extra=core_logger.context(
            user_id=user_id, provider=provider, recent=recent, durable=core_config.settings.JOBS_ENABLED
        ),
    )
    return _status(job, state)


def _status(
    job: core_job_status.JobRef, state: core_attempt_state.SyncState
) -> health_ingestion_schema.HealthSyncStatus:
    """Return what a client reads of a sync."""
    provider, recent = health_ingestion_sync_state_store.read_job_subject(job)
    return health_ingestion_schema.HealthSyncStatus.model_validate(
        {
            **job.envelope(),
            "status": state.status,
            "error_code": state.error_code,
            "provider": provider,
            "recent": recent,
            "retry_after": state.retry_at,
            "start_date": state.start_date,
            "end_date": state.end_date,
        }
    )


def read_sync_job(
    job: core_job_status.JobRef, state: platform_providers.StateProvider
) -> health_ingestion_schema.HealthSyncStatus | None:
    """Read the status of a health sync job.

    Args:
        job: The job's reference.
        state: The platform state provider.

    Returns:
        The job's status, or None when its record is gone or belongs to a later sync.
    """
    found = _States(state).read_job(job)
    return None if found is None else _status(*found)


def request_range_sync(
    provider: str,
    user_id: uuid.UUID,
    start_date: date,
    end_date: date,
    states: _States,
    db: Session,
) -> health_ingestion_schema.HealthSyncStatus:
    """Queue a sync of a user's health data for a range of days they asked for.

    Args:
        provider: The provider to sync from.
        user_id: The user to sync.
        start_date: First day of the range.
        end_date: Last day of the range.
        states: Shared store of the sync's state.
        db: Database session.

    Returns:
        The sync's initial status.

    Raises:
        InvalidInputError: When ``end_date`` is in the future or ``start_date`` is before the earliest day the account
            may sync.
        JobAlreadyRunningError: When a range sync of this provider is already pending for the user.
    """
    limits = users_integration.get_account_limits(user_id, db)
    core_sync_runner.validate_range(
        start_date,
        end_date,
        users_integration.local_today(user_id, db),
        history_allowed=limits.bulk_import_allowed,
        detail_days=limits.health_detail_days,
    )
    return _queue(
        provider,
        user_id,
        start_date,
        end_date,
        states,
        db,
        source=health_ingestion_constants.SYNC_SOURCE_API,
    )


def _end_pending_syncs(provider: str, user_id: uuid.UUID, states: _States) -> None:
    """End a user's pending syncs of a provider, and tell them which days a range was for.

    A job of one still queued does nothing, and one that is running stores nothing more. The claims are free for the
    next syncs.

    Args:
        provider: The provider.
        user_id: The user.
        states: Shared store of the sync's state.

    Raises:
        StateUnavailableError: When a sync's state cannot be read.
    """
    ended: list[str] = []
    for recent in (True, False):
        kind = health_ingestion_sync_state_store.sync_kind(provider, recent=recent)
        job_id = states.pending_job_id(user_id, kind)
        if job_id is None or not states.close_pending(user_id, kind, job_id=job_id):
            continue
        ended.append(str(job_id))
        if not recent:
            _notify_range_finished(provider, user_id, job_id, states, core_job_status.JobState.FAILED, None)
    if ended:
        logger.info(
            "The pending health syncs of a provider were ended by a new link of it",
            extra=core_logger.context(user_id=user_id, provider=provider, job_ids=ended),
        )


def request_first_sync(provider: str, user_id: uuid.UUID, states: _States) -> None:
    """Queue a sync of the last ``FIRST_SYNC_DAYS`` days of a user who has just linked a provider.

    A sync still pending was asked of the account linked before, so it is ended first, and the user of a range is
    told. An account that may not sync that far back gets the days it may. Best effort: the account is linked whatever
    happens here, and the user can ask for the range again, so a sync that cannot be queued is logged and dropped.

    Args:
        provider: The provider the user linked.
        user_id: The user.
        states: Shared store of the sync's state.
    """
    try:
        _end_pending_syncs(provider, user_id, states)
        with core_database.SessionLocal() as db:
            today = users_integration.local_today(user_id, db)
            limits = users_integration.get_account_limits(user_id, db)
            earliest = core_sync_runner.earliest_day(
                today, history_allowed=limits.bulk_import_allowed, detail_days=limits.health_detail_days
            )
            _queue(
                provider,
                user_id,
                max(earliest, today - timedelta(days=health_ingestion_constants.FIRST_SYNC_DAYS - 1)),
                today,
                states,
                db,
                source=health_ingestion_constants.SYNC_SOURCE_LINK,
            )
    except (core_exceptions.DomainError, core_local_pool.PoolFullError, SQLAlchemyError) as err:
        logger.warning(
            "The health history of a newly linked account could not be queued",
            exc_info=err,
            extra=core_logger.context(user_id=user_id, provider=provider),
        )


def _sync_recent_for_user(
    provider: health_ingestion_contracts.HealthProvider, user_id: uuid.UUID, states: _States
) -> None:
    """Queue one user's recent health data for a worker, or for the in-process pool without durable jobs.

    The days count back from today in the user's own timezone, as providers date their records by the user's day. A user
    whose previous pull is still pending is skipped: the days overlap the next run, so nothing is lost.

    Args:
        provider: The provider.
        user_id: The user to sync.
        states: Shared store of the sync's state.

    Raises:
        PoolFullError: When the in-process pool stayed full for the whole wait.
    """
    with core_database.SessionLocal() as db:
        end_date = users_integration.local_today(user_id, db)
        # Return the connection to the pool now: queueing may wait minutes for a pool slot.
        db.close()
        try:
            _queue(
                provider.name,
                user_id,
                end_date - timedelta(days=provider.recent_days - 1),
                end_date,
                states,
                db,
                source=health_ingestion_constants.SYNC_SOURCE_SCHEDULER,
                recent=True,
                wait_seconds=health_ingestion_constants.SCHEDULED_SLOT_WAIT_SECONDS,
            )
        except core_exceptions.ConflictError:
            logger.debug(
                "A recent health pull is already pending",
                extra=core_logger.context(user_id=user_id, provider=provider.name),
            )


def sync_recent(states: _States) -> None:
    """Queue the recent days of every user linked to a registered provider.

    Each user's sync is queued, for a worker with durable jobs or for the in-process pool without them, so users are
    isolated and never run on this thread. Linked users are read a page at a time in short sessions, and neither one
    user nor one provider failing stops the rest. Without durable jobs a full pool is waited on; if it stays full the
    pass stops, and the next run starts over.

    Args:
        states: Shared store of the syncs' state.
    """
    for provider in health_ingestion_provider_registry.registered():
        try:
            _sync_recent_for_provider(provider, states)
        except core_local_pool.PoolFullError:
            logger.warning(
                "The recent health pull stopped: the in-process pool stayed full",
                extra=core_logger.context(provider=provider.name),
            )
            return
        except SQLAlchemyError as err:
            logger.error(
                "Error reading the users linked to a health provider",
                exc_info=err,
                extra=core_logger.context(provider=provider.name),
            )


def _sync_recent_for_provider(provider: health_ingestion_contracts.HealthProvider, states: _States) -> None:
    """Queue the recent days of every user linked to a provider; one user failing does not stop the rest.

    Args:
        provider: The provider.
        states: Shared store of the syncs' state.

    Raises:
        PoolFullError: When the in-process pool stayed full for a user's whole wait.
        SQLAlchemyError: When a page of linked users cannot be read.
    """
    for user_ids in core_pagination.iter_keyset_pages(
        functools.partial(_linked_page, provider), lambda user_id: user_id
    ):
        for user_id in user_ids:
            try:
                _sync_recent_for_user(provider, user_id, states)
            except core_local_pool.PoolFullError:
                raise
            except Exception as err:
                logger.error(
                    "Error queueing a user's recent health pull",
                    exc_info=err,
                    extra=core_logger.context(user_id=user_id, provider=provider.name),
                )


def _linked_page(provider: health_ingestion_contracts.HealthProvider, after_id: uuid.UUID | None) -> list[uuid.UUID]:
    return provider.linked_user_ids(after_id, _USERS_PAGE_SIZE)


def redispatch_deferred(states: _States, clock: platform_providers.ClockProvider) -> int:
    """Queue again the range syncs whose rate limit has cleared, from where they stopped.

    Args:
        states: Shared store of the syncs' state.
        clock: The platform clock, which says which syncs are due.

    Returns:
        The number of syncs queued again.

    Raises:
        StateUnavailableError: When the list of deferred syncs cannot be read.
    """

    def requeue(provider: str, user_id: uuid.UUID, job_id: uuid.UUID, state: core_attempt_state.SyncState) -> None:
        """Hand one due range sync to a worker or the pool again, with the range it was queued with.

        Args:
            provider: The provider being synced.
            user_id: The user being synced.
            job_id: The deferred job.
            state: Its state, which holds the range.

        Raises:
            PoolFullError: When the in-process pool is full; it is not waited on.
            SQLAlchemyError: When the event cannot be staged for a worker.
        """
        payload = _Payload.model_validate(
            {
                "user_id": user_id,
                "job_id": job_id,
                "provider": provider,
                "start_date": state.start_date,
                "end_date": state.end_date,
            }
        )
        if core_config.settings.JOBS_ENABLED:
            with core_database.SessionLocal() as db:
                health_ingestion_event_publishers.publish_sync_requested(
                    payload, db, source=health_ingestion_constants.SYNC_SOURCE_SCHEDULER
                )
        else:
            _sync_pool.submit(_run_on_pool, payload, states)

    return sum(
        core_sync_runner.redispatch_deferred(
            states,
            health_ingestion_sync_state_store.sync_kind(provider.name, recent=False),
            provider.name,
            clock.now(),
            functools.partial(requeue, provider.name),
            ranged=True,
        )
        for provider in health_ingestion_provider_registry.registered()
    )
