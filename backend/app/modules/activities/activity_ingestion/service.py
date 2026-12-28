"""Accepting and running activity ingestion jobs.

Activities enter on a user's request three ways — an uploaded file, a provider
refresh and a bulk import (:mod:`bulk_import_service`) — and all work the same
way: the route accepts, returns a handle, and the work runs on a background
worker. ``accept_*`` runs in the request; ``run_*_job`` is the job body,
deliberately identical whichever executor calls it (the durable worker when
``JOBS_ENABLED``, the in-process pool otherwise), so the client contract does not
change with the deployment.

This service owns the transaction for every job row: the entry points hand it
the storage provider and it stages, publishes and commits.

Nothing here is transport-aware: it takes a user id and a session, returns the
job handles it queued, and raises :mod:`core.exceptions` so the same call works
from a future CLI or scheduled trigger without constructing an HTTP response.
"""

import contextlib
import uuid
from collections.abc import Callable, Collection, Generator, Iterable, Iterator
from datetime import UTC, datetime, timedelta
from itertools import batched

import jasil.audit as jasil_audit
import jasil.orm as jasil_orm
import jasil.providers as platform_providers
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

import core.blob_sweep as core_blob_sweep
import core.database as core_database
import core.exceptions as core_exceptions
import core.hashing as core_hashing
import core.job_status as core_job_status
import core.local_pool as core_local_pool
import core.logger as core_logger
import core.pagination as core_pagination
import core.sync_range as core_sync_range
import core.sync_runner as core_sync_runner
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_ingestion.audit_actions as activity_ingestion_audit_actions
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.activities.activity_ingestion.crud as activity_ingestion_crud
import modules.activities.activity_ingestion.dispatch_service as activity_ingestion_dispatch_service
import modules.activities.activity_ingestion.event_publishers as activity_ingestion_event_publishers
import modules.activities.activity_ingestion.events as activity_ingestion_events
import modules.activities.activity_ingestion.provider_registry as activity_ingestion_provider_registry
import modules.activities.activity_ingestion.refresh_entry_service as activity_ingestion_refresh_entry_service
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.activities.activity_ingestion.upload_entry_service as activity_ingestion_upload_entry_service
import modules.server_settings.integration_service as server_settings_integration
import modules.websocket.integration_service as websocket_integration

logger = core_logger.get_logger(__name__)

# Failure classes the owner can act on, mapped to a stable code. Anything not
# listed collapses to PROCESSING_FAILED: the exception text can carry filesystem
# paths and parser internals, so only this closed set ever reaches a client.
_ERROR_CODES: dict[type[Exception], activity_ingestion_constants.IngestionJobErrorCode] = {
    core_exceptions.UnsupportedFormatError: activity_ingestion_constants.IngestionJobErrorCode.UNSUPPORTED_FORMAT,
    # Before their base class, which is matched in order.
    core_exceptions.MissingManifestError: activity_ingestion_constants.IngestionJobErrorCode.MISSING_MANIFEST,
    core_exceptions.UnknownExportLayoutError: activity_ingestion_constants.IngestionJobErrorCode.UNKNOWN_EXPORT_LAYOUT,
    core_exceptions.InvalidInputError: activity_ingestion_constants.IngestionJobErrorCode.INVALID_FILE,
}


def error_code_for(error: Exception) -> activity_ingestion_constants.IngestionJobErrorCode:
    """Map an exception to the sanitized code shown to the uploader.

    Args:
        error: The failure raised by the import.

    Returns:
        The matching error code, or ``PROCESSING_FAILED``.
    """
    for error_type, code in _ERROR_CODES.items():
        if isinstance(error, error_type):
            return code
    return activity_ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED


def _created_activities_are_gone(job: activity_ingestion_schema.ActivityIngestionJobRead, db: Session) -> bool:
    """Whether a finished import's result no longer exists.

    A key stands for "this upload was done". Once every activity the import
    created has been deleted, that is no longer true, and replaying the job would
    report a success that left nothing behind.

    Args:
        job: The job the key was accepted with.
        db: Database session.

    Returns:
        True when the job completed having created activities and none remain.
    """
    if job.status != core_job_status.JobState.SUCCEEDED or not job.activity_ids:
        return False
    return not activity_integration.filter_existing_activity_ids(job.activity_ids, db)


def require_same_request(stored_fingerprint: str | None, fingerprint: str | None) -> None:
    """Refuse an ``Idempotency-Key`` that comes back with different content.

    Answering with the first job would tell the client the second request was accepted when it never will be.

    Args:
        stored_fingerprint: The fingerprint the key was first used with.
        fingerprint: The fingerprint of the request being checked.

    Raises:
        IdempotencyKeyReusedError: When the two differ (422).
    """
    if stored_fingerprint != fingerprint:
        raise core_exceptions.IdempotencyKeyReusedError


def _upload_fingerprint(file_sha256: str | None, app: activity_contracts.SourceApp) -> str | None:
    """Fingerprint an upload: the file's bytes, and the origin when the request names one.

    The origin comes from the request's query, so a key reused with another one is another request. The app that sends
    it is not part of the request. Each part is written with its length, so no two origins read alike.

    Args:
        file_sha256: Hex SHA-256 of the file, or ``None`` when the request carries no key.
        app: The app that sends the file and the origin it names.

    Returns:
        A hex SHA-256 digest, the file's own without an origin; ``None`` without a key.
    """
    if file_sha256 is None or app.origin_app is None:
        return file_sha256
    parts = (file_sha256, app.origin_app, app.origin_name or "")
    return core_hashing.sha256_hex("".join(f"{len(part)}:{part}" for part in parts))


def accept_upload(
    token_user_id: uuid.UUID,
    filename: str | None,
    save_upload: activity_ingestion_upload_entry_service.UploadSaver,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    db: Session,
    *,
    idempotency_key: str | None = None,
    app: activity_contracts.SourceApp = activity_contracts.SourceApp(),
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Stage an uploaded file and queue it for background import.

    The staging write happens before the row is created so a rejected file never
    leaves a job behind. The row and the event are then committed together, so a
    crash between them cannot produce a job nobody will ever run.

    When the caller supplies an ``Idempotency-Key``, a replay returns the
    original job instead of importing the file twice. The activity-level
    content dedup would already stop a duplicate *activity*, but only after the
    file has been stored and parsed — the key short-circuits before either, so a
    client retrying on a flaky connection does not pay for a second 200 MiB
    storage write and a second parse.

    A key is released only when its job completed, recorded the activities it
    created and every one of them has been deleted, so the same file can be
    uploaded again under it instead of replaying a success that left nothing
    behind. A job that failed, is still running or recorded no activities keeps
    its key.

    Reusing a key for *different* content is rejected, before any release, rather
    than answered with the first job: silently returning it would tell the client the second file
    imported when it never will.

    Args:
        token_user_id: Authenticated user ID.
        filename: The client-supplied filename.
        save_upload: Validates the request's upload and streams it to disk.
        storage: The blob-storage provider the upload is staged in.
        isolation: The isolation provider the upload is parsed on.
        db: Database session.
        idempotency_key: Client-supplied key identifying this request.
        app: The app that sends the file, and the app it relays the recording for.

    Returns:
        The accepted upload job, in the pending state — or the job the same key
        was accepted with previously.

    Raises:
        InvalidInputError: When the filename is missing.
        UnsupportedFormatError: When the extension is not a supported format.
        IdempotencyKeyReusedError: When the key was already used for different content.
        ConflictError: When the user already has the maximum number of uploads open.
        DomainError: When the shared upload validators reject the payload.
        PoolFullError: On the local profile, when the in-process pool is full.
    """
    activity_ingestion_dispatch_service.require_capacity()
    if not idempotency_key:
        # Before the body is read: a refused upload costs the server nothing. A keyed request may be a
        # replay, which the cap must not refuse, so it checks once the key is looked up.
        _ensure_upload_room(token_user_id, db)
    received = activity_ingestion_upload_entry_service.receive_upload(
        filename, save_upload, fingerprint=idempotency_key is not None
    )
    request_fingerprint = _upload_fingerprint(received.fingerprint, app)

    release_staged = False
    if idempotency_key:
        try:
            # Counted before the key lookup: each statement sees what was committed before it began, so an
            # original the count includes is one the lookup finds too, and its repeat is replayed, not refused.
            open_uploads = activity_ingestion_crud.count_open_uploads(token_user_id, db)
            prior = activity_ingestion_crud.get_job_for_idempotency(
                idempotency_key, token_user_id, activity_ingestion_constants.IngestionJobKind.UPLOAD, db
            )
            if prior is not None:
                require_same_request(prior[1], request_fingerprint)
                if _created_activities_are_gone(prior[0], db):
                    # Staged here and committed with the new job below, so the key
                    # is never left free without a job holding it.
                    activity_ingestion_crud.release_idempotency_key(prior[0].id, db)
                    release_staged = True
                    logger.info(
                        "Released the idempotency key of an upload whose activities were deleted",
                        extra=core_logger.context(user_id=token_user_id, job_id=prior[0].id),
                    )
                    prior = None
            if prior is None:
                _refuse_past_upload_cap(open_uploads)
        except Exception:
            # The upload is on local disk and nothing else will remove it.
            activity_ingestion_upload_entry_service.discard_received_upload(received)
            raise
        if prior is not None:
            replayed = prior[0]
            activity_ingestion_upload_entry_service.discard_received_upload(received)
            logger.info(
                "Replayed activity upload returned the original job",
                extra=core_logger.context(user_id=token_user_id, job_id=replayed.id),
            )
            return replayed

    if not release_staged:
        # The cap and lookup reads hold a pooled connection until the transaction ends, and the staged
        # upload can be 200 MiB. A staged key release stays pending: it commits with the new job.
        db.rollback()
    staged_key = activity_ingestion_upload_entry_service.store_received_upload(received, storage)
    job_id = uuid.uuid4()

    try:
        # The count above was a cheap early refusal; this one decides. The lock is held until the commit
        # below, so concurrent uploads of one user count and insert one at a time. A request with the same key
        # that held the lock first has committed by now, so its job is looked up before the cap can refuse the
        # repeat.
        activity_ingestion_crud.lock_user_uploads(token_user_id, db)
        raced = (
            activity_ingestion_crud.get_job_for_idempotency(
                idempotency_key, token_user_id, activity_ingestion_constants.IngestionJobKind.UPLOAD, db
            )
            if idempotency_key
            else None
        )
        if raced is None:
            _ensure_upload_room(token_user_id, db)
            activity_ingestion_crud.create_ingestion_job(
                job_id,
                token_user_id,
                activity_ingestion_constants.IngestionJobKind.UPLOAD,
                db,
                # ``filename`` is non-None here: ``receive_upload`` rejects a missing one.
                filename=str(filename),
                staged_key=staged_key,
                idempotency_key=idempotency_key,
                request_fingerprint=request_fingerprint,
                app=app,
            )
            # Durable profile: staged in the transactional outbox on this session
            # and committed with the job row, then relayed into a retryable
            # processing_jobs row. A staging failure propagates, so the caller gets
            # a 500 rather than a 202 for an upload that was never queued.
            activity_ingestion_dispatch_service.commit_or_publish(
                db,
                publish=lambda commit: activity_ingestion_event_publishers.publish_file_uploaded(
                    job_id, token_user_id, db, commit=commit
                ),
            )
    except IntegrityError:
        # Two requests carrying the same key raced past the check above. The
        # constraint is what actually decides; the loser reports the winner's job. The rollback comes
        # first: it releases the user's upload lock, which must not wait on a storage call.
        db.rollback()
        activity_ingestion_upload_entry_service.discard_staged_upload(staged_key, storage)
        prior = (
            activity_ingestion_crud.get_job_for_idempotency(
                idempotency_key, token_user_id, activity_ingestion_constants.IngestionJobKind.UPLOAD, db
            )
            if idempotency_key
            else None
        )
        if prior is None:
            raise
        replayed, fingerprint = prior
        require_same_request(fingerprint, request_fingerprint)
        return replayed
    except Exception:
        # The row is gone (or never committed), so nothing will consume the staged bytes. The rollback
        # comes first: it releases the user's upload lock, which must not wait on a storage call.
        db.rollback()
        activity_ingestion_upload_entry_service.discard_staged_upload(staged_key, storage)
        raise
    if raced is not None:
        # The rollback releases the user's upload lock before the storage call.
        db.rollback()
        activity_ingestion_upload_entry_service.discard_staged_upload(staged_key, storage)
        replayed, fingerprint = raced
        require_same_request(fingerprint, request_fingerprint)
        return replayed

    # No durable worker drains the queue on the local profile, so the parse runs
    # on the background pool and leaves the request threadpool alone. In-flight
    # work is lost on restart, which is the reliability gap durable jobs close.
    run_in_background_or_fail(run_upload_job, job_id, storage, isolation)

    logger.info(
        "Activity upload accepted for background import",
        extra=core_logger.context(user_id=token_user_id, job_id=job_id),
    )
    return activity_ingestion_crud.get_ingestion_job(job_id, token_user_id, db) or _pending_view(
        job_id, activity_ingestion_constants.IngestionJobKind.UPLOAD, str(filename)
    )


def _ensure_upload_room(user_id: uuid.UUID, db: Session) -> None:
    """Refuse an upload while the user has the maximum number of uploads open.

    Args:
        user_id: The uploading user.
        db: Database session.

    Raises:
        ConflictError: When the user's pending, processing and deferred uploads are at the cap.
    """
    _refuse_past_upload_cap(activity_ingestion_crud.count_open_uploads(user_id, db))


def _refuse_past_upload_cap(open_uploads: int) -> None:
    """Refuse an upload when the user's open uploads are at the cap.

    Args:
        open_uploads: The user's pending, processing and deferred uploads.

    Raises:
        ConflictError: When ``open_uploads`` is at the cap.
    """
    limit = activity_ingestion_constants.MAX_OPEN_UPLOADS_PER_USER
    if open_uploads >= limit:
        raise core_exceptions.ConflictError(
            f"You already have {limit} uploads in progress. Wait for one to finish, then upload again"
        )


def _pending_view(
    job_id: uuid.UUID,
    kind: activity_ingestion_constants.IngestionJobKind,
    filename: str | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Build the pending response when the row cannot be re-read.

    Only reachable if the job completed and was pruned between the commit and
    the read-back; returning the handle the caller needs is better than a 500.

    Args:
        job_id: The accepted job identifier.
        kind: Whether this job imports an upload or syncs from providers.
        filename: Original client filename, for an upload.
        window_start: Start of the range, for a date-range refresh.
        window_end: End of the range, for a date-range refresh.

    Returns:
        A pending view of the job.
    """
    now = datetime.now(UTC)
    return activity_ingestion_schema.ActivityIngestionJobRead(
        id=job_id,
        kind=kind.job_kind,
        filename=filename,
        window_start=window_start,
        window_end=window_end,
        status=core_job_status.JobState.QUEUED,
        created_at=now,
        updated_at=now,
    )


def list_jobs(
    user_id: uuid.UUID,
    db: Session,
    *,
    kinds: Collection[str],
    status: core_job_status.JobState | None,
    before: tuple[datetime, uuid.UUID] | None,
    limit: int,
) -> list[activity_ingestion_schema.ActivityIngestionJobRead]:
    """List a user's ingestion jobs, newest first.

    Args:
        user_id: The job owner.
        db: Database session.
        kinds: The job kinds to list, as clients name them (``activity_upload``).
        status: Only jobs in this state, or ``None`` for any.
        before: Only jobs strictly older than this ``(created_at, id)`` position, or ``None`` from the newest.
        limit: The most jobs to return.

    Returns:
        The jobs, at most ``limit``.
    """
    return activity_ingestion_crud.list_ingestion_jobs(
        user_id,
        [activity_ingestion_constants.IngestionJobKind.from_job_kind(kind) for kind in kinds],
        activity_ingestion_constants.statuses_for_state(status) if status is not None else None,
        before,
        limit,
        db,
    )


def _range_refresh_already_open(running_id: uuid.UUID | None) -> core_exceptions.ConflictError:
    """Build the refusal of a second date-range sync of one provider, naming the one that is open.

    Args:
        running_id: The open range refresh's job id, or ``None`` when it finished after the refusal was decided.

    Returns:
        A conflict that carries the open job's id, or a plain one without an id.
    """
    detail = "A date-range sync of this provider is already running"
    if running_id is None:
        return core_exceptions.ConflictError(detail)
    return core_exceptions.JobAlreadyRunningError(detail, job_id=running_id)


def accept_refresh(
    token_user_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
    db: Session,
    *,
    provider: str | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Queue a provider refresh for background execution.

    The provider fetch runs in the job, never on the request path.

    Args:
        token_user_id: Authenticated user ID.
        storage: The blob-storage provider handed to the in-process fallback.
        db: Database session.
        provider: Sync only this provider; ``None`` syncs every linked one.
        window_start: Start of the window to fetch; ``None`` means the last day.
        window_end: End of the window to fetch; ``None`` means now.

    Returns:
        The accepted refresh job, in the pending state.

    Raises:
        ConflictError: When a window is given and the user already has an open date-range refresh of
            this provider; it names that job.
        PoolFullError: On the local profile, when the in-process pool is full.
    """
    if window_start is not None and provider is not None:
        running_id = activity_ingestion_crud.get_open_range_refresh_job_id(token_user_id, provider, db)
        if running_id is not None:
            raise _range_refresh_already_open(running_id)
    activity_ingestion_dispatch_service.require_capacity()
    job_id = uuid.uuid4()

    try:
        activity_ingestion_crud.create_ingestion_job(
            job_id,
            token_user_id,
            activity_ingestion_constants.IngestionJobKind.REFRESH,
            db,
            provider=provider,
            window_start=window_start,
            window_end=window_end,
        )
    except IntegrityError as err:
        # Two requests passed the lookup above together; the unique index on the open range refresh decides
        # which one runs. The insert fails before anything is published or submitted.
        db.rollback()
        if window_start is None or provider is None:
            raise
        raise _range_refresh_already_open(
            activity_ingestion_crud.get_open_range_refresh_job_id(token_user_id, provider, db)
        ) from err
    activity_ingestion_dispatch_service.commit_or_publish(
        db,
        publish=lambda commit: activity_ingestion_event_publishers.publish_refresh_requested(
            job_id, token_user_id, db, commit=commit
        ),
    )
    try:
        activity_ingestion_dispatch_service.run_in_background(_run_refresh_on_pool, job_id, storage)
    except core_local_pool.PoolFullError:
        _withdraw_refresh(job_id)
        raise

    logger.info(
        "Provider refresh accepted for background sync",
        extra=core_logger.context(user_id=token_user_id, job_id=job_id, provider=provider),
    )
    return activity_ingestion_crud.get_ingestion_job(job_id, token_user_id, db) or _pending_view(
        job_id,
        activity_ingestion_constants.IngestionJobKind.REFRESH,
        window_start=window_start,
        window_end=window_end,
    )


def run_refresh_job(job_id: uuid.UUID, storage: platform_providers.StorageProvider) -> bool:
    """Pull the job's window from the linked providers in chunks, recording the outcome.

    The job body for both executors. It is synchronous and runs on a worker thread; the providers open their
    own short sessions, so none is held here while a provider is being called. The row is read, marked
    processing and committed in one short session, and each checkpoint and the outcome are recorded in others.

    The window is walked in chunks of the provider's declared ``WindowLimit`` (with no provider named, the
    strictest registered one: :func:`refresh_entry_service.window_limit`), at most
    ``core.sync_range.CHECKPOINT_DAYS`` days each. After each chunk but the last the job records where the next
    one starts (its ``cursor``), so a retry, a redispatch after a rate limit or a pass that ended at its budget
    resumes there. A window the job did not name is the default one, a single chunk. Only that refresh lists the
    activities it stored: the list of a long range would grow without bound.

    A provider that is rate limited defers the job instead: its row records when the limit
    clears and this returns, so a retry never runs into the limit. Each checkpoint restarts the count of those
    deferrals, and a refresh deferred ``core.sync_runner.MAX_DEFERRALS_WITHOUT_PROGRESS`` times in a row without one
    is failed at the next limit (:func:`defer_ingestion_job`). A refresh whose claim
    another worker took over stops without writing to the job (:func:`stop_on_lost_claim`).

    Args:
        job_id: The ``activity_ingestion_jobs`` row to process.
        storage: The blob-storage provider, for discarding a staged upload.

    A pass has the same time budget on both profiles: a durable worker continues the job, and the in-process
    pool queues its next pass (:func:`_run_refresh_on_pool`), so a long range never holds a worker from the jobs
    queued behind it.

    Returns:
        ``True`` when the pass stopped at its time budget with chunks left, the job released at its cursor for
        the next pass; ``False`` when the job ended, was left to another worker, or is not this run's to work.

    Raises:
        ClaimHeldError: On the durable profile, when an earlier run's claim on the job has not run out
            (:func:`claim_job`).
        Exception: Whatever the provider sync raised, so the caller can retry.
    """
    with core_database.SessionLocal() as db:
        scope = activity_ingestion_crud.get_refresh_scope(job_id, db)
        if scope is None:
            logger.debug("Skipping an unknown refresh job", extra=core_logger.context(job_id=job_id))
            return False
        claim_token = claim_job(job_id, db)
        if claim_token is None:
            logger.debug(
                "Skipping a refresh job that already finished or is claimed elsewhere",
                extra=core_logger.context(job_id=job_id),
            )
            return False
        db.commit()
    owner, provider, window_start, window_end, cursor = scope
    # A job that names its window is a date-range sync; one that names none is the scheduled or manual refresh.
    named_window = window_start is not None
    start, end = activity_ingestion_refresh_entry_service.resolve_window(window_start, window_end)
    walk_start = datetime.fromisoformat(cursor) if cursor is not None else start
    deadline = core_sync_runner.pass_deadline()

    def touch() -> None:
        """Tell the job row the refresh is alive, so a long chunk keeps its claim; a lost claim is raised."""
        try:
            with core_database.SessionLocal() as db:
                activity_ingestion_crud.touch_claimed_job(job_id, db, claim_token=claim_token)
                db.commit()
        except SQLAlchemyError as err:
            logger.warning(
                "Could not touch a refresh while it runs",
                exc_info=err,
                extra=core_logger.context(job_id=job_id),
            )

    with stop_on_lost_claim(job_id):
        activity_ids: list[uuid.UUID] = []

        def sync_window(chunk_start: datetime, chunk_end: datetime) -> None:
            """Fetch one chunk from the linked providers, keeping the ids a default-window refresh lists."""
            activities = activity_ingestion_refresh_entry_service.sync_linked_providers(
                owner, chunk_start, chunk_end, provider=provider, touch=touch
            )
            if not named_window:
                activity_ids.extend(activity.id for activity in activities if activity.id is not None)

        def checkpoint(next_start: datetime, ends_pass: bool) -> None:
            """Record where the next chunk starts, releasing the job when the pass ends here."""
            with core_database.SessionLocal() as db:
                activity_ingestion_crud.record_refresh_progress(
                    job_id,
                    next_start.astimezone(UTC).isoformat(),
                    db,
                    claim_token=claim_token,
                    release=ends_pass,
                )
                db.commit()
            logger.debug(
                "Refresh checkpoint recorded",
                extra=core_logger.context(user_id=owner, job_id=job_id, cursor=next_start),
            )

        try:
            limit = activity_ingestion_refresh_entry_service.window_limit(owner, provider)
            resume_at = core_sync_range.walk_instants(
                walk_start,
                end,
                limit,
                sync_window,
                on_chunk=checkpoint,
                deadline=deadline,
            )
            if resume_at is not None:
                logger.debug(
                    "Refresh pass ended at its time budget with chunks left",
                    extra=core_logger.context(user_id=owner, job_id=job_id),
                )
                return True
        except core_exceptions.JobClaimLostError:
            # The job is another worker's now: nothing here releases, fails or retries it.
            raise
        except activity_ingestion_refresh_entry_service.RefreshDeferredError as deferral:
            # Not a failure and not a retry: the durable job ends here without using an attempt, and
            # redispatch_deferred_refreshes queues the refresh again once the limit has cleared. The cursor
            # already points at the unfinished chunk, which is fetched again then. A refresh deferred too often
            # without progress is failed instead.
            defer_ingestion_job(job_id, deferral.retry_at, claim_token, storage)
            return False
        except Exception:
            if not activity_ingestion_dispatch_service.worker_retries():
                # Nothing will retry, so leave the caller a terminal state
                # instead of a job stuck at "processing".
                fail_ingestion_job(
                    job_id,
                    activity_ingestion_constants.IngestionJobErrorCode.PROVIDER_UNAVAILABLE,
                    storage,
                    claim_token=claim_token,
                )
            else:
                release_ingestion_job(job_id, claim_token)
            raise

        with core_database.SessionLocal() as db:
            activity_ingestion_crud.mark_completed(job_id, activity_ids, db, claim_token=claim_token)
            _commit_ended_jobs([job_id], db)
        announce_job(owner, job_id, activity_ingestion_constants.IngestionJobKind.REFRESH)
        logger.info(
            "Refresh job synced provider activities",
            extra=core_logger.context(user_id=owner, job_id=job_id),
        )
    return False


def _run_refresh_on_pool(job_id: uuid.UUID, storage: platform_providers.StorageProvider) -> None:
    """Run a refresh on the in-process pool, handing each next pass to the back of the pool's queue.

    A full pool cannot take that pass, so the job waits for the next :func:`redispatch_deferred_refreshes`
    (:func:`_hand_over_refresh`) and this thread is free for the jobs queued behind it. A pool that is shutting down
    takes none, and :func:`resume_orphaned_local_jobs` runs the job again from its cursor at the next start.

    Args:
        job_id: The ``activity_ingestion_jobs`` row to process.
        storage: The blob-storage provider, for discarding a staged upload.
    """
    while run_refresh_job(job_id, storage):
        try:
            if not activity_ingestion_dispatch_service.run_next_pass_in_background(
                _run_refresh_on_pool, job_id, storage
            ):
                logger.debug(
                    "The ingestion pool is shutting down, so a refresh stops at its pass",
                    extra=core_logger.context(job_id=job_id),
                )
            return
        except core_local_pool.PoolFullError:
            _hand_over_refresh(job_id)
            return


def _hand_over_refresh(job_id: uuid.UUID) -> None:
    """Leave the next pass of a refresh to the redispatch, for a pool that has no room for it now.

    The job waits ``deferred`` with its cursor and claim held and no ``retry_after``: it is due at once, counts as
    no deferral and reads as queued, as it waits for no rate limit. A database failure is logged, not raised; the
    job then stays pending until the stale-job sweep fails it.

    Args:
        job_id: The refresh whose pass stopped with chunks left.
    """
    try:
        with core_database.SessionLocal() as db:
            handed_over = activity_ingestion_crud.defer_released_job(job_id, db)
            db.commit()
    except SQLAlchemyError as err:
        # An unavailable database passes, like a failed terminal write; any other database error is a fault.
        if jasil_orm.is_database_unavailable(err):
            logger.warning(
                "Could not hand a refresh over to the redispatch",
                extra=core_logger.context(job_id=job_id, error=type(err).__name__),
            )
        else:
            logger.error(
                "Could not hand a refresh over to the redispatch",
                exc_info=err,
                extra=core_logger.context(job_id=job_id),
            )
        return
    logger.debug(
        "The ingestion pool is full, so the next pass of a refresh waits for the redispatch",
        extra=core_logger.context(job_id=job_id, handed_over=handed_over),
    )


# One scheduler replica enqueues the periodic refreshes; the jobs themselves are
# claimed by any worker.
_REFRESH_FANOUT_BATCH_SIZE = 200


def enqueue_scheduled_refreshes(
    storage: platform_providers.StorageProvider,
) -> int:
    """Queue one refresh job per user who has linked a provider.

    Each user is an independent job, so it is retried, rate-limited and spread across workers on
    its own, and one slow or failing account cannot hold up the rest. Users are
    read a page at a time from each provider's own notion of "linked", and a user
    linked to several providers gets one job, which syncs all of them.

    A user whose previous refresh has not finished is skipped rather than queued
    behind it, so a backed-up queue does not grow by a job per user per run. The
    default window overlaps the next run, so a skipped user loses nothing.

    Args:
        storage: The blob-storage provider handed to the in-process fallback.

    Returns:
        The number of refresh jobs queued.
    """
    queued = 0
    seen: set[uuid.UUID] = set()
    for provider in activity_ingestion_provider_registry.registered():

        def linked_page(
            after_id: uuid.UUID | None, provider: activity_ingestion_provider_registry.ActivityProvider = provider
        ) -> list[uuid.UUID]:
            return provider.linked_user_ids(after_id, _REFRESH_FANOUT_BATCH_SIZE)

        for user_ids in core_pagination.iter_keyset_pages(linked_page, lambda user_id: user_id):
            fresh = [user_id for user_id in user_ids if user_id not in seen]
            seen.update(fresh)
            if fresh:
                queued += _queue_refresh_batch(fresh, storage)

    if queued:
        logger.info("Scheduled refresh queued provider syncs", extra=core_logger.context(queued=queued))
    else:
        logger.debug("Scheduled refresh: nothing to queue")
    return queued


def _queue_refresh_batch(user_ids: list[uuid.UUID], storage: platform_providers.StorageProvider) -> int:
    """Create and dispatch refresh jobs for a batch of users in one transaction.

    Args:
        user_ids: Users to refresh.
        storage: The blob-storage provider handed to the in-process fallback.

    Returns:
        The number of jobs queued (users with a default-window refresh already in
        flight are skipped; a date-range refresh does not hold one back).
    """
    with core_database.SessionLocal() as db:
        busy = activity_ingestion_crud.get_user_ids_with_open_default_refresh(user_ids, db)
        jobs = [(uuid.uuid4(), user_id) for user_id in user_ids if user_id not in busy]
        if not jobs:
            return 0
        for job_id, user_id in jobs:
            activity_ingestion_crud.create_ingestion_job(
                job_id, user_id, activity_ingestion_constants.IngestionJobKind.REFRESH, db
            )
        _dispatch_refresh_jobs(jobs, db)
    # Outside the session: the pool may make this wait minutes for a slot.
    _start_refresh_jobs(jobs, storage)
    logger.debug("Queued a batch of provider refresh jobs", extra=core_logger.context(count=len(jobs)))
    return len(jobs)


def _dispatch_refresh_jobs(jobs: list[tuple[uuid.UUID, uuid.UUID]], db: Session) -> None:
    """Make staged refresh jobs durable: committed, with a worker event on the durable profile.

    Args:
        jobs: ``(job id, user id)`` of each staged job.
        db: The session holding the staged rows; committed here.
    """
    activity_ingestion_dispatch_service.commit_or_publish(
        db,
        publish=lambda commit: activity_ingestion_event_publishers.publish_refresh_requests(jobs, db, commit=commit),
    )
    logger.debug("Committed provider refresh jobs", extra=core_logger.context(count=len(jobs)))


def _start_refresh_jobs(
    jobs: list[tuple[uuid.UUID, uuid.UUID]],
    storage: platform_providers.StorageProvider,
    *,
    keep_when_full: bool = False,
) -> int:
    """Start committed refresh jobs on the in-process pool, waiting for slots; a worker runs them when durable.

    The pool holds fewer jobs than a large install has linked users, so each job waits for a slot rather
    than failing, and the same users do not lose every run. Once a wait times out the pool is not
    draining, so the rest of the batch is turned away without waiting again: failed, or with ``keep_when_full``
    left for the next redispatch (:func:`_hand_over_refresh`), which a job that already holds a cursor or has
    waited out a rate limit needs.

    Args:
        jobs: ``(job id, user id)`` of each committed job.
        storage: The blob-storage provider handed to the in-process fallback.
        keep_when_full: Leave a job the full pool turns away deferred instead of failing it.

    Returns:
        The number of jobs the full pool turned away.
    """
    wait_seconds = activity_ingestion_constants.SCHEDULED_SLOT_WAIT_SECONDS
    turned_away = 0
    for job_id, _user_id in jobs:
        try:
            if keep_when_full:
                _submit_refresh_or_keep(job_id, storage, wait_seconds)
            else:
                run_in_background_or_fail(_run_refresh_on_pool, job_id, storage, wait_seconds=wait_seconds)
        except core_local_pool.PoolFullError:
            wait_seconds = 0
            turned_away += 1
            logger.warning(
                "A provider refresh could not start: the in-process pool is full",
                extra=core_logger.context(job_id=job_id, kept=keep_when_full),
            )
    return turned_away


def _submit_refresh_or_keep(
    job_id: uuid.UUID, storage: platform_providers.StorageProvider, wait_seconds: float
) -> None:
    """Start a released refresh on the pool, or leave it for the next redispatch when the pool has no room.

    Args:
        job_id: The released refresh.
        storage: The blob-storage provider handed to the in-process fallback.
        wait_seconds: How long to wait for a pool slot; ``0`` refuses at once.

    Raises:
        PoolFullError: When the pool refused the job, after it was left deferred.
    """
    try:
        if wait_seconds:
            activity_ingestion_dispatch_service.run_in_background_waiting(
                wait_seconds, _run_refresh_on_pool, job_id, storage
            )
        else:
            activity_ingestion_dispatch_service.run_in_background(_run_refresh_on_pool, job_id, storage)
    except core_local_pool.PoolFullError:
        _hand_over_refresh(job_id)
        raise


# One scheduler replica releases deferred refreshes; the jobs themselves are claimed by any worker.
_DEFERRED_REDISPATCH_BATCH_SIZE = 200


def redispatch_deferred_refreshes(
    storage: platform_providers.StorageProvider,
) -> int:
    """Queue again the refreshes whose provider rate limit has cleared.

    A refresh that hit a rate limit ended as ``deferred`` with the time the limit clears. This
    returns each one whose time has passed to ``pending`` and hands it to a worker, or to the
    in-process pool without durable jobs, so a rate-limited sync resumes by itself on either profile.
    A refresh the full pool has no room for stays deferred, due at once, for the next run. It is
    also the refresh whose pass the pool could not queue (:func:`_hand_over_refresh`), with no
    rate limit to wait for. A job released here but lost before it ran (the process stopped) is
    failed by the stale-job sweep. A default-window refresh is covered again by the scheduled refresh;
    a date-range refresh is not, so it is failed by the 24 h sweep, or resumed at a local restart
    (:func:`resume_orphaned_local_jobs`).

    Args:
        storage: The blob-storage provider handed to the in-process fallback.

    Returns:
        The number of refresh jobs queued again, those the full pool kept for the next run excluded.
    """
    released = 0
    while True:
        with core_database.SessionLocal() as db:
            jobs = activity_ingestion_crud.release_due_deferred_jobs(_DEFERRED_REDISPATCH_BATCH_SIZE, db)
            if not jobs:
                break
            _dispatch_refresh_jobs(jobs, db)
        for job_id, user_id in jobs:
            announce_job(user_id, job_id, activity_ingestion_constants.IngestionJobKind.REFRESH)
        turned_away = _start_refresh_jobs(jobs, storage, keep_when_full=True)
        released += len(jobs) - turned_away
        # A full pool leaves the rest for the next run: releasing them again now would only meet it again.
        if turned_away or len(jobs) < _DEFERRED_REDISPATCH_BATCH_SIZE:
            break
    if released:
        logger.info("Deferred provider refreshes queued again", extra=core_logger.context(count=released))
    return released


def run_upload_job(
    job_id: uuid.UUID, storage: platform_providers.StorageProvider, isolation: platform_providers.IsolationProvider
) -> None:
    """Import a staged upload, recording the outcome on the job row.

    The job body for both executors. Opens its own session because neither the
    durable worker nor the background pool has a request-scoped one.

    Failure handling splits on whether another attempt could plausibly succeed.
    A rejected file (bad format, unreadable payload) fails identically every
    time, so it is recorded as terminal immediately rather than burning five
    attempts before telling the user. A server-side fault is left to propagate
    so the durable runner retries it with backoff, and the staged blob is kept
    so that retry has something to read \u2014 unless nothing will retry, which is
    the case when durable jobs are off and the fallback pool runs each job once.
    An upload whose claim another worker took over stops without writing to the job
    or dropping its blob (:func:`stop_on_lost_claim`).

    Args:
        job_id: The ``activity_upload_jobs`` row to process.
        storage: The blob-storage provider the upload was staged in.
        isolation: The isolation provider the upload is parsed on.

    Raises:
        ClaimHeldError: On the durable profile, when an earlier run's claim on the job has not run out
            (:func:`claim_job`).
        Exception: Whatever the import raised, so the caller can retry.
    """
    with core_database.SessionLocal() as db:
        work_item = activity_ingestion_crud.get_job_work_item(job_id, db)
        if work_item is None:
            # Already consumed — a retry after the import succeeded, or a job
            # whose row was pruned. Nothing to do, and re-running would be wrong.
            logger.debug(
                "Skipping an upload job with no staged upload",
                extra=core_logger.context(job_id=job_id),
            )
            return
        user_id, staged_key = work_item.user_id, work_item.staged_key
        claim_token = claim_job(job_id, db)
        if claim_token is None:
            logger.debug(
                "Skipping an upload job that already finished or is claimed elsewhere",
                extra=core_logger.context(job_id=job_id),
            )
            return
        db.commit()

    with stop_on_lost_claim(job_id), core_database.SessionLocal() as db:
        try:
            created = activity_ingestion_upload_entry_service.process_staged_upload(
                user_id, staged_key, storage, isolation, db, app=work_item.app
            )
        except (
            core_exceptions.UnsupportedFormatError,
            core_exceptions.InvalidInputError,
            core_exceptions.PayloadTooLargeError,
        ) as err:
            # The file itself is the problem, so every retry reaches the same
            # verdict: record it now and drop the blob nothing will read again.
            # Returning rather than raising keeps the runner from spending an
            # attempt (and a backoff) re-running a job that is already terminal;
            # the outcome the owner reads is on the job row.
            fail_ingestion_job(job_id, error_code_for(err), storage, staged_key, claim_token=claim_token)
            logger.warning(
                "Upload job rejected its file",
                extra=core_logger.context(user_id=user_id, job_id=job_id, error_code=error_code_for(err).value),
            )
            return
        except Exception:
            # Server-side, possibly transient. Keep the blob for the retry, and
            # only give up here when there is no retry to wait for.
            if not activity_ingestion_dispatch_service.worker_retries():
                fail_ingestion_job(
                    job_id,
                    activity_ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED,
                    storage,
                    staged_key,
                    claim_token=claim_token,
                )
            else:
                release_ingestion_job(job_id, claim_token)
            raise

        # ``Activity.id`` is typed optional on the read model even though a
        # persisted activity always has one, so filter rather than assert: an
        # id-less entry would only mean the client cannot refresh that one row.
        activity_ids = [activity.id for activity in created or [] if activity.id is not None]
        if not activity_ids:
            activity_ingestion_crud.mark_failed(
                job_id,
                activity_ingestion_constants.IngestionJobErrorCode.NO_ACTIVITIES_FOUND,
                db,
                claim_token=claim_token,
            )
            db.commit()
            announce_job(user_id, job_id, activity_ingestion_constants.IngestionJobKind.UPLOAD)
            # After the outcome is committed: a crash before this line retries
            # against the blob rather than finding it gone.
            activity_ingestion_upload_entry_service.discard_staged_upload(staged_key, storage)
            logger.info(
                "Upload job produced no activities",
                extra=core_logger.context(user_id=user_id, job_id=job_id),
            )
            return
        activity_ingestion_crud.mark_completed(job_id, activity_ids, db, claim_token=claim_token)
        db.commit()
        announce_job(user_id, job_id, activity_ingestion_constants.IngestionJobKind.UPLOAD)
        activity_ingestion_upload_entry_service.discard_staged_upload(staged_key, storage)
        logger.info(
            "Upload job imported activities",
            extra=core_logger.context(user_id=user_id, job_id=job_id, activity_count=len(activity_ids)),
        )


class ClaimHeldError(Exception):
    """A delivery found its job claimed by a run whose lease has not run out.

    Attributes:
        retry_at: When that claim runs out and a run may take the job over, on the database clock.
    """

    def __init__(self, job_id: uuid.UUID, retry_at: datetime) -> None:
        """Name the job and when its claim runs out.

        Args:
            job_id: The job identifier.
            retry_at: When the claim runs out.
        """
        super().__init__(f"ingestion job {job_id} is claimed until {retry_at.isoformat()}")
        self.retry_at = retry_at


def claim_job(job_id: uuid.UUID, db: Session) -> uuid.UUID | None:
    """Stage this run's claim of a job (not committed).

    On the durable profile a delivery may find the job still claimed by an earlier run: one that lost the database
    and could not release it, whose outage retry comes back sooner than the lease, or one on a worker the reaper
    requeued from its last heartbeat, before the claim's own lease ran out. That delivery is the job's only one, so
    ending it would leave the job ``processing`` until the stale-job sweep fails it; it is refused with the instant
    the claim runs out instead, for the handler to run again then. The in-process pool retries nothing, so a run there
    leaves a held job to the run that holds it.

    Args:
        job_id: The job identifier.
        db: Database session.

    Returns:
        The claim token when this run now owns the job, ``None`` when there is nothing for it to run: the job is
        unknown, finished or waiting on purpose, or, on the in-process pool, another run holds it.

    Raises:
        ClaimHeldError: On the durable profile, when another run's claim on the job is still inside its lease.
    """
    lease = activity_ingestion_dispatch_service.claim_lease()
    claim_token = activity_ingestion_crud.mark_processing(job_id, db, lease=lease)
    if claim_token is None and activity_ingestion_dispatch_service.worker_retries():
        lapse = activity_ingestion_crud.get_claim_lapse(job_id, db, lease=lease)
        if lapse is not None:
            raise ClaimHeldError(job_id, lapse)
    return claim_token


@contextlib.contextmanager
def stop_on_lost_claim(job_id: uuid.UUID) -> Generator[None]:
    """End a job body that lost its claim on the job, without writing to the job again.

    Every write of a job body names its claim, and raises ``JobClaimLostError`` once the claim's lease expired and
    another worker claimed the job, or the job was closed. The job is then someone else's, so the body neither
    releases, fails nor retries it: the error stops here instead of reaching the runner, whose retry or dead-letter
    close would write to a job another worker holds.

    Args:
        job_id: The job the body works on.

    Yields:
        Nothing; a lost claim inside the block is logged and ends the block.
    """
    try:
        yield
    except core_exceptions.JobClaimLostError as lost:
        logger.warning(
            "An ingestion job was claimed by another worker or closed; this worker stopped without writing to it",
            exc_info=lost,
            extra=core_logger.context(job_id=job_id),
        )


def release_ingestion_job(job_id: uuid.UUID, claim_token: uuid.UUID) -> None:
    """Return a failed attempt's job to ``pending`` so the runner's retry can claim it.

    Separate session because the caller's may be in a failed transaction. A
    database failure here is logged, not raised: the retry then waits out the lease.

    Args:
        job_id: The job identifier.
        claim_token: The caller's claim on the job.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    try:
        with core_database.SessionLocal() as db:
            activity_ingestion_crud.release_job(job_id, db, claim_token=claim_token)
            db.commit()
    except SQLAlchemyError as err:
        # An unavailable database passes, and the lease brings the job back; any other database error is a fault.
        if jasil_orm.is_database_unavailable(err):
            logger.warning(
                "Could not release an ingestion job for retry",
                extra=core_logger.context(job_id=job_id, error=type(err).__name__),
            )
        else:
            logger.error(
                "Could not release an ingestion job for retry", exc_info=err, extra=core_logger.context(job_id=job_id)
            )


def defer_ingestion_job(
    job_id: uuid.UUID, retry_at: datetime, claim_token: uuid.UUID, storage: platform_providers.StorageProvider
) -> None:
    """Record that a claimed refresh waits for a provider's rate limit to clear, or give it up.

    ``retry_at`` comes from this process's clock, so only the wait it leaves is taken from it; the database counts
    the wait from its own clock, which decides when the refresh is due. A refresh already deferred
    ``core.sync_runner.MAX_DEFERRALS_WITHOUT_PROGRESS`` times in a row without a checkpoint is failed with
    ``TOO_MANY_REQUESTS`` instead (:func:`fail_ingestion_job`), so a refresh a provider keeps refusing ends and its
    owner is told.

    Args:
        job_id: The job identifier.
        retry_at: When the refresh may run again, by this process's clock.
        claim_token: The caller's claim on the job.
        storage: The blob-storage provider :func:`fail_ingestion_job` takes.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    with core_database.SessionLocal() as db:
        deferrals = activity_ingestion_crud.get_deferrals_without_progress(job_id, db, claim_token=claim_token)
        if not core_sync_runner.deferrals_exhausted(deferrals):
            wait = max(retry_at - datetime.now(UTC), timedelta(0))
            activity_ingestion_crud.mark_deferred(job_id, wait, db, claim_token=claim_token)
            owner = activity_ingestion_crud.get_job_owner(job_id, db)
            db.commit()
            logger.info(
                "Provider refresh deferred until the rate limit clears",
                extra=core_logger.context(job_id=job_id, wait_seconds=round(wait.total_seconds())),
            )
            if owner is not None:
                announce_job(owner, job_id, activity_ingestion_constants.IngestionJobKind.REFRESH)
            return
    logger.warning(
        "A provider refresh kept meeting a rate limit without progress and was failed",
        extra=core_logger.context(job_id=job_id, deferrals=deferrals),
    )
    fail_ingestion_job(
        job_id, activity_ingestion_constants.IngestionJobErrorCode.TOO_MANY_REQUESTS, storage, claim_token=claim_token
    )


def _withdraw_refresh(job_id: uuid.UUID) -> None:
    """Remove a refresh the full pool turned away right after it was accepted, as if it was never accepted.

    Nothing was announced for the job and nobody claimed it, so it ends with no terminal write, no
    ``activity.range_refresh_finished`` and no hint; the row's delete frees the unique index on an open range
    refresh so the user can ask again. A database failure is logged, not raised, so it never masks the refusal;
    the stale-job sweep then fails the row.

    Args:
        job_id: The accepted refresh.
    """
    try:
        with core_database.SessionLocal() as db:
            activity_ingestion_crud.delete_pending_job(job_id, db)
            db.commit()
    except SQLAlchemyError as err:
        # An unavailable database passes, like a failed terminal write; any other database error is a fault.
        if jasil_orm.is_database_unavailable(err):
            logger.warning(
                "Could not remove a refresh the pool turned away",
                extra=core_logger.context(job_id=job_id, error=type(err).__name__),
            )
        else:
            logger.error(
                "Could not remove a refresh the pool turned away",
                exc_info=err,
                extra=core_logger.context(job_id=job_id),
            )


def run_in_background_or_fail[*Ts](
    run: Callable[[uuid.UUID, platform_providers.StorageProvider, *Ts], object],
    job_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
    *providers: *Ts,
    wait_seconds: float = 0,
) -> None:
    """Run a committed job on the in-process pool, closing it when the pool turns it away.

    Args:
        run: The job body.
        job_id: The committed job.
        storage: The blob-storage provider handed to the job.
        *providers: The other providers the job body takes after ``storage``.
        wait_seconds: How long to wait for a pool slot; ``0`` refuses at once. Waiting is for scheduled work,
            which holds no database session and no request.

    Raises:
        PoolFullError: When the pool filled after the request was admitted, or stayed full for the whole
            wait. The job is failed first, so it does not sit pending and block the user's next one.
    """
    try:
        if wait_seconds:
            activity_ingestion_dispatch_service.run_in_background_waiting(
                wait_seconds, run, job_id, storage, *providers
            )
        else:
            activity_ingestion_dispatch_service.run_in_background(run, job_id, storage, *providers)
    except core_local_pool.PoolFullError:
        fail_ingestion_job(job_id, activity_ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED, storage)
        raise


def announce_job(user_id: uuid.UUID, job_id: uuid.UUID, kind: activity_ingestion_constants.IngestionJobKind) -> None:
    """Tell the job's owner it changed state, so their client does not wait for its poll.

    Called when a job ends, is deferred for a rate limit or is queued again. Call it after the state is committed.

    Args:
        user_id: The job's owner.
        job_id: The job identifier.
        kind: What the job ingests.
    """
    websocket_integration.push_job_changed(user_id, job_id, kind.job_kind)


def _commit_ended_jobs(job_ids: Iterable[uuid.UUID], db: Session) -> None:
    """Commit the terminal writes of some jobs, publishing the end of each date-range refresh among them.

    The events are staged in the transaction that holds the writes, so a refresh does not end without its event,
    and a refresh the caller found already ended (its write changed nothing) is not among ``job_ids``.

    Args:
        job_ids: The jobs the caller just completed or failed on ``db``.
        db: The session holding the terminal writes, which this commits.
    """
    ends = [end for job_id in job_ids if (end := activity_ingestion_crud.get_range_refresh_end(job_id, db))]
    activity_ingestion_event_publishers.publish_range_refresh_finished(ends, db, commit=db.commit)
    logger.debug("Committed ended ingestion jobs", extra=core_logger.context(range_refreshes=len(ends)))


def stage_bulk_import_end(
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    import_source: str,
    error_code: activity_ingestion_constants.IngestionJobErrorCode | None,
    db: Session,
    *,
    files_total: int,
    files_done: int,
    files_skipped: int,
    files_failed: int,
) -> None:
    """Stage the audit row and the end event of a bulk import job that ended, in the transaction that ends it.

    The job runs without the request, so the row names the system as the actor and the user as the owner.

    Args:
        job_id: The bulk-import job.
        user_id: The user who started it.
        import_source: The job's format name.
        error_code: Why the import failed as a whole, or ``None`` for one that ran to the end.
        db: The session holding the job's terminal write.
        files_total: Importable files the job found.
        files_done: Files handled without error.
        files_skipped: Of ``files_done``, the files that added nothing.
        files_failed: Files that could not be imported.
    """
    jasil_audit.stage(
        db,
        activity_ingestion_audit_actions.IMPORT_COMPLETE,
        outcome=jasil_audit.Outcome.SUCCESS if error_code is None else jasil_audit.Outcome.FAILURE,
        target_type="activity_ingestion_job",
        target_id=str(job_id),
        target_owner_id=str(user_id),
        details=activity_ingestion_audit_actions.ImportCompleteDetails(
            format=activity_ingestion_audit_actions.format_name(import_source),
            files_total=files_total,
            files_done=files_done,
            files_skipped=files_skipped,
            files_failed=files_failed,
        ),
    )
    activity_ingestion_event_publishers.publish_bulk_import_finished(
        activity_ingestion_events.BulkImportFinishedPayload(
            user_id=user_id,
            job_id=job_id,
            import_source=import_source,
            outcome="succeeded" if error_code is None else "failed",
            error_code=error_code,
            files_imported=files_done - files_skipped,
            files_skipped=files_skipped,
            files_failed=files_failed,
        ),
        db,
    )


def _stage_failed_bulk_import(
    job_id: uuid.UUID, error_code: activity_ingestion_constants.IngestionJobErrorCode, db: Session
) -> None:
    """Stage the failure row and the end event of a job that was just failed, when it is a bulk import.

    Args:
        job_id: The job that was failed on ``db``.
        error_code: The reason recorded on it.
        db: The session holding the failure.
    """
    state = activity_ingestion_crud.get_bulk_import_state(job_id, db)
    if state is not None:
        stage_bulk_import_end(
            job_id,
            state.user_id,
            state.import_source,
            error_code,
            db,
            files_total=state.files_total,
            files_done=state.files_done,
            files_skipped=state.files_skipped,
            files_failed=state.files_failed,
        )


def fail_ingestion_job(
    job_id: uuid.UUID,
    error_code: activity_ingestion_constants.IngestionJobErrorCode,
    storage: platform_providers.StorageProvider,
    staged_key: str | None = None,
    *,
    claim_token: uuid.UUID | None = None,
) -> None:
    """Record a terminal failure on a job and drop its staged upload.

    Separate session because the caller's may be in a failed transaction. A
    database failure is logged, not raised, so it never masks the failure being
    recorded; the staged upload is then kept, because its row still names it.

    Args:
        job_id: The job identifier.
        error_code: Sanitized failure reason.
        storage: The blob-storage provider the staged upload lives in.
        staged_key: Storage key to discard, when the caller already knows it.
            Omitted by the dead-letter path, which reads it from the row.
        claim_token: The caller's claim, when a job body fails the job it holds; ``None`` closes a job nobody
            holds (dead-lettered, turned away by the pool, or never staged).

    Raises:
        JobClaimLostError: When ``claim_token`` is given and the caller no longer holds the job; nothing is
            recorded and the staged upload is kept for the worker that does.
    """
    try:
        with core_database.SessionLocal() as db:
            if staged_key is None:
                work_item = activity_ingestion_crud.get_job_work_item(job_id, db)
                staged_key = work_item.staged_key if work_item else None
            failed = activity_ingestion_crud.mark_failed(job_id, error_code, db, claim_token=claim_token)
            if failed is not None:
                _stage_failed_bulk_import(job_id, error_code, db)
            _commit_ended_jobs([job_id] if failed is not None else [], db)
    except SQLAlchemyError as err:
        # Never mask the original failure with a bookkeeping one. An unavailable database passes, and the lease
        # brings the job back; any other database error is a fault.
        if jasil_orm.is_database_unavailable(err):
            logger.warning(
                "Could not mark an upload job failed",
                extra=core_logger.context(job_id=job_id, error=type(err).__name__),
            )
        else:
            logger.error("Could not mark an upload job failed", exc_info=err, extra=core_logger.context(job_id=job_id))
        return

    if failed is not None:
        announce_job(failed[0], job_id, failed[1])
    # After the row is terminal, so a crash in between leaves a readable blob
    # rather than a job pointing at bytes that are gone.
    if staged_key is not None:
        activity_ingestion_upload_entry_service.discard_staged_upload(staged_key, storage)


# Single-runner lock name: the deletes are idempotent, but the lock keeps the
# work from being duplicated across replicas.


def prune_expired_ingestion_jobs(
    clock: platform_providers.ClockProvider,
) -> None:
    """Prune finished upload jobs older than the durable-job retention window.

    Mirrors :func:`jasil.retention.prune_expired_records`: same schedule, same
    ``jobs_retention_days`` server setting, read at each run, same platform lock so only one replica does
    the work. It cannot live in that module because ``activity_upload_jobs`` is
    a domain table and the substrate must not import a domain module.

    The window is shared rather than given its own setting because these rows
    are job history with the same lifecycle as ``processing_jobs``: an operator
    asking to keep job history for N days means all of it.

    Only terminal rows are removed. Pending and processing jobs are in-flight
    work whose owner is still polling, and deleting one would strand both the
    poller and the staged blob.

    Args:
        clock: The platform clock provider.

    Raises:
        ServiceUnavailableError: If the server settings do not exist; nothing is deleted.
    """
    with core_database.SessionLocal() as db:
        retention_days = server_settings_integration.get_record_retention(db).jobs_days
        if retention_days == 0:
            return
        cutoff = clock.now() - timedelta(days=retention_days)
        deleted = activity_ingestion_crud.delete_jobs_before(cutoff, db)
        db.commit()

    if deleted:
        logger.info(
            "Ingestion job prune: deleted finished upload job rows",
            extra=core_logger.context(deleted=deleted, retention_days=retention_days),
        )
    else:
        logger.debug("Ingestion job prune: nothing to delete")


def sweep_stale_bulk_import_errors(storage: platform_providers.StorageProvider) -> int:
    """Delete failed bulk-import files kept past the job retention window.

    The files are kept for the user to inspect, so they follow the ``jobs_retention_days`` server setting,
    read at each run, like the job history they belong to. 0 keeps them.

    Args:
        storage: The platform storage provider.

    Returns:
        How many files were removed.

    Raises:
        ServiceUnavailableError: If the server settings do not exist; nothing is deleted.
    """
    with core_database.SessionLocal() as db:
        retention_days = server_settings_integration.get_record_retention(db).jobs_days
    if retention_days == 0:
        return 0

    removed = core_blob_sweep.sweep_aged_blobs(
        storage, activity_ingestion_constants.BULK_IMPORT_ERROR_STORAGE_AREA, retention_days * 86400
    )
    if removed:
        logger.info(
            "Removed stale failed bulk-import files",
            extra=core_logger.context(removed=removed, retention_days=retention_days),
        )
    else:
        logger.debug("Failed bulk-import file sweep: nothing to delete")
    return removed


# A pending or processing job that has not changed state for this long is no
# longer being worked on: the local pool lost it in a restart, or its loop died.
# Generous on purpose: a large local bulk import leaves later files ``pending``
# for hours, and a durable job can sit out its retries and backoff. A job that
# was in fact still queued and runs later overwrites this outcome with its own.
_STALE_JOB_AGE = timedelta(hours=24)

# A folder import is packed on one node's in-process pool, which a restart discards, and holds the
# user's one import slot until it is closed. The packing node touches the job while it works, so a job
# quiet for this long was lost and does not need to wait out ``_STALE_JOB_AGE``.
_STALE_UNSTAGED_BULK_AGE = timedelta(minutes=15)

#: Stale jobs failed per transaction, so one pass over a long backlog never holds them all at once.
_STALE_JOB_BATCH_SIZE = 200

#: Job ids named in the pass's log line; the count says how many there were.
_STALE_JOB_LOGGED_IDS = 50


def fail_stale_ingestion_jobs(
    clock: platform_providers.ClockProvider,
    storage: platform_providers.StorageProvider,
) -> None:
    """Fail ingestion jobs that stopped progressing, and drop their staged uploads.

    Nothing else ever closes a job whose work was lost: the prune removes only
    terminal rows, so the owner would poll ``pending`` forever and the staged
    upload would stay in storage.

    Args:
        clock: The platform clock provider.
        storage: The blob-storage provider the uploads were staged in.
    """
    failed_count = 0
    failed_ids: list[uuid.UUID] = []
    now = clock.now()
    cutoff = now - _STALE_JOB_AGE
    unstaged_bulk_cutoff = now - _STALE_UNSTAGED_BULK_AGE
    while True:
        with core_database.SessionLocal() as db:
            failed = activity_ingestion_crud.fail_jobs_idle_since(
                cutoff,
                activity_ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED,
                _STALE_JOB_BATCH_SIZE,
                db,
                unstaged_bulk_cutoff=unstaged_bulk_cutoff,
            )
            for job_id, _ in failed:
                _stage_failed_bulk_import(
                    job_id, activity_ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED, db
                )
            _commit_ended_jobs([job_id for job_id, _ in failed], db)

        # After the rows are terminal, matching ``fail_ingestion_job``.
        for job_id, staged_key in failed:
            if staged_key is not None:
                activity_ingestion_upload_entry_service.discard_staged_upload(staged_key, storage)
            if len(failed_ids) < _STALE_JOB_LOGGED_IDS:
                failed_ids.append(job_id)
        failed_count += len(failed)
        if len(failed) < _STALE_JOB_BATCH_SIZE:
            break

    if failed_count:
        logger.warning(
            "Failed ingestion jobs that stopped progressing",
            extra=core_logger.context(
                failed=failed_count,
                job_ids=[str(failed_id) for failed_id in failed_ids],
                idle_hours=_STALE_JOB_AGE.total_seconds() / 3600,
            ),
        )
    else:
        logger.debug("Stale ingestion jobs: none found")


def fail_orphaned_local_refreshes() -> int:
    """Fail the default-window refreshes a restart cost the in-process pool, so the next run queues them again.

    Without durable jobs a pending or processing refresh lives only in the pool, which a restart
    discards. Its row would otherwise make the fan-out skip the user until the stale-job reaper
    fails it a day later. A date-range refresh is not failed here: the next run does not cover its
    window, so :func:`resume_orphaned_local_jobs` runs it again from its cursor. Does nothing when a
    durable worker or a sibling web worker may still own the row.

    Returns:
        The number of refreshes failed.
    """
    if not activity_ingestion_dispatch_service.pool_owns_jobs():
        logger.debug("Orphaned refresh cleanup: the in-process pool does not own the jobs")
        return 0
    with core_database.SessionLocal() as db:
        failed = activity_ingestion_crud.fail_open_default_refresh_jobs(
            activity_ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED, db
        )
        db.commit()
    if failed:
        logger.warning(
            "Failed default-window provider refreshes lost with the in-process pool",
            extra=core_logger.context(failed=failed),
        )
    return failed


# The open jobs are read one page at a time, so a restart with many of them never loads them all at once.
_RESUME_PAGE_SIZE = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE


def resume_orphaned_local_jobs(
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    run_bulk_import: Callable[
        [uuid.UUID, platform_providers.StorageProvider, platform_providers.IsolationProvider], object
    ],
) -> int:
    """Run again the uploads, bulk imports and date-range refreshes a restart cost the in-process pool.

    Without durable jobs an open upload, bulk import or date-range refresh lives only in the pool, which a
    restart discards. Their rows, and the staged blobs of the first two, survive, and a re-run is safe: an
    upload is deduplicated by content, a bulk import continues after its cursor, a range refresh continues
    from the chunk its cursor names, and no job row is created, so the unique indexes on open jobs are
    untouched. An upload or bulk import with no staged blob has nothing to run (a folder import that was
    still being packed when the process stopped; its files were not consumed), so it is failed; a range
    refresh stages no blob. A deferred range refresh is left to :func:`redispatch_deferred_refreshes`. A job
    the full pool turns away is failed by :func:`run_in_background_or_fail`. Does nothing when a durable
    worker or a sibling web worker may still own the rows. The open jobs are read one page at a time, so a
    restart never loads them all into memory at once.

    Args:
        storage: The blob-storage provider the uploads were staged in.
        isolation: The isolation provider the resumed uploads and bulk imports parse their files on.
        run_bulk_import: The bulk-import job body, passed in because its module imports this one.

    Returns:
        The number of jobs submitted to the pool.
    """
    if not activity_ingestion_dispatch_service.pool_owns_jobs():
        logger.debug("Orphaned job resume: the in-process pool does not own the jobs")
        return 0
    with core_database.SessionLocal() as db:
        activity_ingestion_crud.release_processing_jobs(db)
        db.commit()

    def fetch_page(after: tuple[datetime, uuid.UUID] | None) -> list[activity_ingestion_contracts.OpenResumableJob]:
        with core_database.SessionLocal() as db:
            return activity_ingestion_crud.list_open_resumable_jobs(after, _RESUME_PAGE_SIZE, db)

    submitted = 0
    unresumable = 0
    turned_away = 0
    for page in core_pagination.iter_keyset_pages(
        fetch_page, lambda job: (job.created_at, job.id), page_size=_RESUME_PAGE_SIZE
    ):
        for job in page:
            is_refresh = job.kind is activity_ingestion_constants.IngestionJobKind.REFRESH
            if job.staged_key is None and not is_refresh:
                fail_ingestion_job(
                    job.id, activity_ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED, storage
                )
                unresumable += 1
                continue
            try:
                if is_refresh:
                    run_in_background_or_fail(_run_refresh_on_pool, job.id, storage)
                elif job.kind is activity_ingestion_constants.IngestionJobKind.UPLOAD:
                    run_in_background_or_fail(run_upload_job, job.id, storage, isolation)
                else:
                    run_in_background_or_fail(run_bulk_import, job.id, storage, isolation)
            except core_local_pool.PoolFullError:
                turned_away += 1
                continue
            submitted += 1
    if submitted or unresumable or turned_away:
        logger.warning(
            "Resumed uploads, bulk imports and date-range refreshes lost with the in-process pool",
            extra=core_logger.context(
                resumed=submitted, failed_without_archive=unresumable, failed_pool_full=turned_away
            ),
        )
    return submitted


# Staged blobs are normally removed with their job. This sweeps what a crash, a
# lost event or a failed delete left behind. The age sits well past the longest
# time a live job can still need its blob: the stale-job reaper fails a job after
# a day.
_STAGED_UPLOAD_MIN_AGE = timedelta(days=2)
_STAGED_BLOB_BATCH_SIZE = 500


def _aged_keys(storage: platform_providers.StorageProvider, area: str, prefix: str, older_than: float) -> Iterator[str]:
    """Yield the keys under a prefix last modified before a cutoff.

    Args:
        storage: The blob-storage provider.
        area: The storage area to scan.
        prefix: Key root to scan.
        older_than: Epoch seconds; newer blobs are skipped.
    """
    for key, modified in storage.iter_objects(area, prefix):
        if modified < older_than:
            yield key


def sweep_stale_staged_blobs(
    clock: platform_providers.ClockProvider,
    storage: platform_providers.StorageProvider,
) -> int:
    """Delete staged upload and archive blobs that no job names and nothing will read.

    A staged blob is removed with its job, but a crash between committing the
    outcome and deleting it, or a failed delete, leaves one that no row names.
    Each batch is looked up in a short session of its own that closes before the
    listing goes on or a blob is deleted, so no connection waits on object storage.

    Args:
        clock: The platform clock provider.
        storage: The blob-storage provider.

    Returns:
        The number of blobs deleted.
    """
    removed = 0
    prefix = activity_ingestion_upload_entry_service.UPLOAD_STAGING_KEY_PREFIX
    area = activity_ingestion_upload_entry_service.UPLOAD_STAGING_STORAGE_AREA
    upload_keys = _aged_keys(storage, area, prefix, (clock.now() - _STAGED_UPLOAD_MIN_AGE).timestamp())
    for batch in batched(upload_keys, _STAGED_BLOB_BATCH_SIZE, strict=False):
        with core_database.SessionLocal() as db:
            referenced = activity_ingestion_crud.get_referenced_staged_keys(
                [key.removeprefix(prefix) for key in batch], db
            )
        for key in batch:
            if key.removeprefix(prefix) not in referenced:
                storage.delete(area, key)
                removed += 1

    if removed:
        logger.info("Removed stale staged ingestion blobs", extra=core_logger.context(removed=removed))
    else:
        logger.debug("Staged blob sweep: nothing stale")
    return removed
