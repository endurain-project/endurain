"""Persistence for activity ingestion jobs.

Pure persistence: staging, parsing and executor choice live in ``service``,
so this module never touches the filesystem and never publishes events.
"""

import dataclasses
import uuid
from collections.abc import Collection, Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, and_, delete, func, or_, select, tuple_, update
from sqlalchemy.orm import Session

import core.database as core_database
import core.exceptions as core_exceptions
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.activities.activity_ingestion.models as activity_ingestion_models
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.activities.activity_ingestion.serializers as activity_ingestion_serializers


def _get_open_job_for_update(job_id: uuid.UUID, db: Session) -> activity_ingestion_models.ActivityIngestionJob | None:
    """Load a job row under a row lock, unless it is unknown or already terminal.

    The lock serializes concurrent writers of the same job across processes, and
    the terminal check keeps a late writer (a dead-lettered job's handler, a folder
    import packed after the stale-job reaper closed it) from overwriting the outcome
    another caller already recorded.

    Args:
        job_id: The job identifier.
        db: Database session.

    Returns:
        The locked, non-terminal job row, or ``None``.
    """
    orm_job = db.get(activity_ingestion_models.ActivityIngestionJob, job_id, with_for_update=True)
    if orm_job is None or orm_job.completed_at is not None:
        return None
    return orm_job


def _get_claimed_job_for_update(
    job_id: uuid.UUID, claim_token: uuid.UUID, db: Session
) -> activity_ingestion_models.ActivityIngestionJob:
    """Load a job row under a row lock for a write by the worker holding the given claim.

    Args:
        job_id: The job identifier.
        claim_token: The token :func:`mark_processing` returned to the caller.
        db: Database session.

    Returns:
        The locked, non-terminal job row the caller still holds.

    Raises:
        JobClaimLostError: When the job is unknown or terminal, or a later claim replaced the caller's.
    """
    orm_job = _get_open_job_for_update(job_id, db)
    if orm_job is None or orm_job.claim_token != claim_token:
        raise core_exceptions.JobClaimLostError()
    return orm_job


def create_ingestion_job(
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    kind: activity_ingestion_constants.IngestionJobKind,
    db: Session,
    *,
    filename: str | None = None,
    staged_key: str | None = None,
    idempotency_key: str | None = None,
    request_fingerprint: str | None = None,
    provider: str | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    import_source: str | None = None,
    files_total: int | None = None,
    app: activity_contracts.SourceApp = activity_contracts.SourceApp(),
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Stage an accepted ingestion request in the pending state (not committed).

    Args:
        job_id: Caller-generated job identifier (UUIDv4).
        user_id: Owner of the request.
        kind: Whether this job imports an upload or syncs from providers.
        db: Database session.
        filename: Original client filename; uploads only, for display.
        staged_key: Storage key of the staged upload awaiting parsing; uploads
            only.
        idempotency_key: Client-supplied ``Idempotency-Key``, unique per user
            and kind.
        request_fingerprint: SHA-256 of what the request sent, stored so a reused
            key carrying different content can be rejected.
        provider: The provider a refresh syncs; ``None`` for every linked one.
        window_start: Start of the window a refresh fetches; refresh only.
        window_end: End of the window a refresh fetches; refresh only.
        import_source: The archive format a bulk import reads; bulk import only.
        files_total: Importable files in a bulk import's archive; bulk import only.
        app: The app that sent the file; uploads only.

    Returns:
        The created ingestion job.

    Raises:
        IntegrityError: If the user already has a job with this idempotency key.
    """
    now = datetime.now(UTC)
    new_job = activity_ingestion_models.ActivityIngestionJob(
        id=job_id,
        user_id=user_id,
        kind=kind.value,
        filename=filename,
        staged_key=staged_key,
        idempotency_key=idempotency_key,
        request_fingerprint=request_fingerprint,
        provider=provider,
        window_start=window_start,
        window_end=window_end,
        import_source=import_source,
        files_total=files_total,
        files_done=0 if import_source is not None else None,
        files_failed=0 if import_source is not None else None,
        files_skipped=0 if import_source is not None else None,
        rows_unmatched=0 if import_source is not None else None,
        failed_files=[] if import_source is not None else None,
        status=activity_ingestion_constants.IngestionJobStatus.PENDING.value,
        created_at=now,
        updated_at=now,
        **dataclasses.asdict(app),
    )
    db.add(new_job)
    db.flush()
    return activity_ingestion_serializers.to_read_schema(new_job)


def get_ingestion_job(
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session,
) -> activity_ingestion_schema.ActivityIngestionJobRead | None:
    """Retrieve one ingestion job belonging to a user.

    Always filtered by ``user_id``: a job id is a bearer-ish handle, and
    scoping the read here means no caller can accidentally expose another user's
    job by forgetting the check.

    Args:
        job_id: The job identifier.
        user_id: Owner the job must belong to.
        db: Database session.

    Returns:
        The ingestion job, or None if it does not exist or belongs to someone else.
    """
    stmt = select(activity_ingestion_models.ActivityIngestionJob).where(
        activity_ingestion_models.ActivityIngestionJob.id == job_id,
        activity_ingestion_models.ActivityIngestionJob.user_id == user_id,
    )
    orm_job = db.scalars(stmt).first()
    return activity_ingestion_serializers.to_read_schema(orm_job) if orm_job else None


def list_ingestion_jobs(
    user_id: uuid.UUID,
    kinds: Collection[activity_ingestion_constants.IngestionJobKind],
    statuses: Collection[activity_ingestion_constants.IngestionJobStatus] | None,
    before: tuple[datetime, uuid.UUID] | None,
    limit: int,
    db: Session,
) -> list[activity_ingestion_schema.ActivityIngestionJobRead]:
    """List a user's ingestion jobs newest first, by ``(created_at, id)``.

    Args:
        user_id: The owner.
        kinds: Only jobs of these kinds.
        statuses: Only jobs in these stored statuses, or ``None`` for any.
        before: Only jobs strictly older than this ``(created_at, id)`` position, or ``None`` from the newest.
        limit: The most jobs to return.
        db: Database session.

    Returns:
        The jobs, at most ``limit``.
    """
    model = activity_ingestion_models.ActivityIngestionJob
    stmt = select(model).where(model.user_id == user_id, model.kind.in_([kind.value for kind in kinds]))
    if statuses is not None:
        stmt = stmt.where(model.status.in_([status.value for status in statuses]))
    if before is not None:
        stmt = stmt.where(tuple_(model.created_at, model.id) < before)
    stmt = stmt.order_by(model.created_at.desc(), model.id.desc()).limit(limit)
    return [activity_ingestion_serializers.to_read_schema(orm_job) for orm_job in db.scalars(stmt)]


def get_job_work_item(job_id: uuid.UUID, db: Session) -> activity_ingestion_contracts.UploadWorkItem | None:
    """Read the owner, staged key and sending app of a job, for the background executor.

    Not user-scoped, unlike :func:`get_ingestion_job`: the caller here is the
    worker acting on an event it was handed, not an HTTP client naming a job.
    Returning the stored ``user_id`` is what keeps the parse attributed to the
    uploader even if the event payload were tampered with.

    Args:
        job_id: The job identifier.
        db: Database session.

    Returns:
        The work item, or None if the job is unknown or its upload was already
        consumed.
    """
    orm_job = db.get(activity_ingestion_models.ActivityIngestionJob, job_id)
    if orm_job is None or orm_job.staged_key is None:
        return None
    return activity_ingestion_contracts.UploadWorkItem(
        orm_job.user_id,
        orm_job.staged_key,
        activity_contracts.SourceApp(orm_job.app_id, orm_job.app_name, orm_job.origin_app, orm_job.origin_name),
    )


def get_job_for_idempotency(
    idempotency_key: str,
    user_id: uuid.UUID,
    kind: activity_ingestion_constants.IngestionJobKind,
    db: Session,
) -> tuple[activity_ingestion_schema.ActivityIngestionJobRead, str | None] | None:
    """Retrieve a user's job by the idempotency key it was accepted with.

    Returns the stored request fingerprint alongside the job: the caller has to
    compare it before treating the request as a replay, because the same key
    carrying different content is a client error rather than a repeat.

    Scoped to the user and kind for the same reason the constraint is: a key is
    only meaningful within the client that generated it, and an unscoped lookup
    would let one caller discover another's job by guessing keys.

    Args:
        idempotency_key: The client-supplied key.
        user_id: Owner the job must belong to.
        kind: The job kind the key was used on.
        db: Database session.

    Returns:
        A ``(job, fingerprint)`` pair, or None if this user has not used that
        key for that kind.
    """
    stmt = select(activity_ingestion_models.ActivityIngestionJob).where(
        activity_ingestion_models.ActivityIngestionJob.idempotency_key == idempotency_key,
        activity_ingestion_models.ActivityIngestionJob.user_id == user_id,
        activity_ingestion_models.ActivityIngestionJob.kind == kind.value,
    )
    orm_job = db.scalars(stmt).first()
    return (activity_ingestion_serializers.to_read_schema(orm_job), orm_job.request_fingerprint) if orm_job else None


def release_idempotency_key(job_id: uuid.UUID, db: Session) -> None:
    """Stage freeing a job's idempotency key so a new request can use it (not committed).

    The job row stays, so its history is intact; only the key (and the fingerprint
    that guarded it) is dropped.

    Args:
        job_id: The job identifier.
        db: Database session.
    """
    model = activity_ingestion_models.ActivityIngestionJob
    db.execute(update(model).where(model.id == job_id).values(idempotency_key=None, request_fingerprint=None))
    db.flush()


def get_job_owner(job_id: uuid.UUID, db: Session) -> uuid.UUID | None:
    """Read the owner of a job, for the background executor.

    Not user-scoped, unlike :func:`get_ingestion_job`: the caller is the worker
    acting on an event it was handed, not an HTTP client naming a job. Reading
    the owner from the row rather than the event payload is what keeps the sync
    attributed to the requester even if the payload were tampered with.

    Args:
        job_id: The job identifier.
        db: Database session.

    Returns:
        The owning user id, or None if the job is unknown.
    """
    orm_job = db.get(activity_ingestion_models.ActivityIngestionJob, job_id)
    return orm_job.user_id if orm_job else None


def get_refresh_scope(
    job_id: uuid.UUID, db: Session
) -> tuple[uuid.UUID, str | None, datetime | None, datetime | None, str | None] | None:
    """Read what a refresh job was asked to sync and how far it got, for the background executor.

    Not user-scoped, for the same reason as :func:`get_job_owner`: the owner and
    scope come from the row, not from an event payload that could be tampered
    with.

    Args:
        job_id: The job identifier.
        db: Database session.

    Returns:
        ``(user_id, provider, window_start, window_end, cursor)``, the cursor being the ISO datetime the next
        chunk of the window starts at (``None`` before the first one finished), or ``None`` when the job is unknown.
    """
    orm_job = db.get(activity_ingestion_models.ActivityIngestionJob, job_id)
    if orm_job is None:
        return None
    return orm_job.user_id, orm_job.provider, orm_job.window_start, orm_job.window_end, orm_job.cursor


def get_range_refresh_end(job_id: uuid.UUID, db: Session) -> activity_ingestion_contracts.RangeRefreshEnd | None:
    """Read how a date-range refresh ended, from the job row a terminal write just recorded.

    Called on the session that made the write, so the row is the one it holds. The days are the ones the user
    asked for: the window is stored as the start of the first day and the end of the last, in UTC.

    Args:
        job_id: The job identifier.
        db: The session that recorded the job's outcome.

    Returns:
        The end, or ``None`` when the job is unknown, has not ended, or is not a date-range refresh of one provider
        (an upload, a bulk import, or a refresh of the default window).
    """
    orm_job = db.get(activity_ingestion_models.ActivityIngestionJob, job_id)
    if (
        orm_job is None
        or orm_job.completed_at is None
        or orm_job.kind != activity_ingestion_constants.IngestionJobKind.REFRESH.value
        or orm_job.window_start is None
        or orm_job.window_end is None
        or orm_job.provider is None
    ):
        return None
    return activity_ingestion_contracts.RangeRefreshEnd(
        user_id=orm_job.user_id,
        job_id=orm_job.id,
        provider=orm_job.provider,
        start_date=orm_job.window_start.astimezone(UTC).date(),
        end_date=orm_job.window_end.astimezone(UTC).date(),
        succeeded=orm_job.status == activity_ingestion_constants.IngestionJobStatus.COMPLETED.value,
        error_code=orm_job.error_code,
    )


def get_user_ids_with_open_default_refresh(user_ids: Sequence[uuid.UUID], db: Session) -> set[uuid.UUID]:
    """Return which of the given users already have a default-window refresh queued or running.

    Lets the scheduled fan-out skip a user whose previous refresh has not finished
    instead of piling a second one behind it. A date-range refresh does not count: it
    can run for hours and must not hold back the regular one.

    Args:
        user_ids: Candidate users.
        db: Database session.

    Returns:
        The subset with a pending, processing or deferred refresh job that has no explicit window.
    """
    if not user_ids:
        return set()
    stmt = select(activity_ingestion_models.ActivityIngestionJob.user_id).where(
        activity_ingestion_models.ActivityIngestionJob.user_id.in_(user_ids),
        activity_ingestion_models.ActivityIngestionJob.kind
        == activity_ingestion_constants.IngestionJobKind.REFRESH.value,
        activity_ingestion_models.ActivityIngestionJob.window_start.is_(None),
        activity_ingestion_models.ActivityIngestionJob.completed_at.is_(None),
    )
    return set(db.scalars(stmt).all())


def get_open_range_refresh_job_id(user_id: uuid.UUID, provider: str, db: Session) -> uuid.UUID | None:
    """Return the id of the user's date-range refresh of a provider that has not finished, if any.

    Args:
        user_id: The user.
        provider: The provider the range refresh syncs.
        db: Database session.

    Returns:
        The open job's id, or ``None``.
    """
    stmt = select(activity_ingestion_models.ActivityIngestionJob.id).where(
        activity_ingestion_models.ActivityIngestionJob.user_id == user_id,
        activity_ingestion_models.ActivityIngestionJob.provider == provider,
        activity_ingestion_models.ActivityIngestionJob.kind
        == activity_ingestion_constants.IngestionJobKind.REFRESH.value,
        activity_ingestion_models.ActivityIngestionJob.window_start.is_not(None),
        activity_ingestion_models.ActivityIngestionJob.completed_at.is_(None),
    )
    return db.scalars(stmt).first()


#: Advisory-lock namespace of a user's upload admission, kept apart from every other advisory lock.
_UPLOAD_LOCK_NAMESPACE = 7311


def lock_user_uploads(user_id: uuid.UUID, db: Session) -> None:
    """Serialise the writers that add an upload job for a user, until the transaction ends.

    A cap read with ``count`` and then enforced by an insert lets concurrent requests each see room and all
    insert, so the writer takes this lock first and counts again under it. It blocks only requests for the
    same user, on whichever replica they land.

    Args:
        user_id: The uploading user.
        db: Database session.
    """
    core_database.lock_user_scope(_UPLOAD_LOCK_NAMESPACE, user_id, db)


def count_open_uploads(user_id: uuid.UUID, db: Session) -> int:
    """Count the user's uploads that are pending, processing or deferred.

    Args:
        user_id: The uploading user.
        db: Database session.

    Returns:
        The number of upload jobs that have not reached a terminal state.
    """
    stmt = (
        select(func.count())
        .select_from(activity_ingestion_models.ActivityIngestionJob)
        .where(
            activity_ingestion_models.ActivityIngestionJob.user_id == user_id,
            activity_ingestion_models.ActivityIngestionJob.kind
            == activity_ingestion_constants.IngestionJobKind.UPLOAD.value,
            activity_ingestion_models.ActivityIngestionJob.completed_at.is_(None),
        )
    )
    return db.scalar(stmt) or 0


def get_active_bulk_import_job_id(user_id: uuid.UUID, db: Session) -> uuid.UUID | None:
    """Return the id of the user's bulk import that has not finished, if any.

    Args:
        user_id: The user.
        db: Database session.

    Returns:
        The running job's id, or ``None``.
    """
    stmt = select(activity_ingestion_models.ActivityIngestionJob.id).where(
        activity_ingestion_models.ActivityIngestionJob.user_id == user_id,
        activity_ingestion_models.ActivityIngestionJob.kind
        == activity_ingestion_constants.IngestionJobKind.BULK_IMPORT.value,
        activity_ingestion_models.ActivityIngestionJob.completed_at.is_(None),
    )
    return db.scalars(stmt).first()


def get_last_folder_import(
    user_id: uuid.UUID, import_source: str, db: Session
) -> activity_ingestion_contracts.LastFolderImport | None:
    """Return the user's latest bulk import of their server folder in one format.

    An uploaded archive has a filename and a folder has none, which tells the two apart.

    Args:
        user_id: The user.
        import_source: The format the folder was read as.
        db: Database session.

    Returns:
        The import, or ``None`` when no folder import of the user is on record.
    """
    stmt = (
        select(
            activity_ingestion_models.ActivityIngestionJob.created_at,
            activity_ingestion_models.ActivityIngestionJob.status,
        )
        .where(
            activity_ingestion_models.ActivityIngestionJob.user_id == user_id,
            activity_ingestion_models.ActivityIngestionJob.kind
            == activity_ingestion_constants.IngestionJobKind.BULK_IMPORT.value,
            activity_ingestion_models.ActivityIngestionJob.import_source == import_source,
            activity_ingestion_models.ActivityIngestionJob.filename.is_(None),
        )
        .order_by(activity_ingestion_models.ActivityIngestionJob.created_at.desc())
        .limit(1)
    )
    row = db.execute(stmt).one_or_none()
    if row is None:
        return None
    return activity_ingestion_contracts.LastFolderImport(
        created_at=row.created_at,
        failed=row.status == activity_ingestion_constants.IngestionJobStatus.FAILED.value,
    )


def get_bulk_import_state(job_id: uuid.UUID, db: Session) -> activity_ingestion_contracts.BulkImportState | None:
    """Read a bulk-import job's resume state, for the background executor.

    Not user-scoped, for the same reason as :func:`get_job_owner`.

    Args:
        job_id: The job identifier.
        db: Database session.

    Returns:
        The state, or ``None`` when the job is unknown or is not a bulk import.
    """
    orm_job = db.get(activity_ingestion_models.ActivityIngestionJob, job_id)
    if orm_job is None or orm_job.kind != activity_ingestion_constants.IngestionJobKind.BULK_IMPORT.value:
        return None
    return activity_ingestion_contracts.BulkImportState(
        user_id=orm_job.user_id,
        import_source=orm_job.import_source or "",
        staged_key=orm_job.staged_key,
        cursor=orm_job.cursor,
        files_total=orm_job.files_total or 0,
        files_done=orm_job.files_done or 0,
        files_failed=orm_job.files_failed or 0,
        files_skipped=orm_job.files_skipped or 0,
        rows_unmatched=orm_job.rows_unmatched or 0,
        files_left_out=orm_job.files_left_out,
        gear_created=orm_job.gear_created,
        gear_skipped=orm_job.gear_skipped,
        components_created=orm_job.components_created,
        components_skipped=orm_job.components_skipped,
        health_imported=orm_job.health_records is not None,
        failed_files=activity_ingestion_serializers.to_failed_files(orm_job.failed_files or []),
        created_at=orm_job.created_at,
        finished=orm_job.completed_at is not None,
    )


def mark_packing(job_id: uuid.UUID, db: Session) -> bool:
    """Stage a folder import as running while its folder is packed (not committed).

    The job holds no claim: only the node that sees the folder packs it, and :func:`attach_bulk_archive` returns it
    to ``pending`` for the worker that imports the archive.

    Args:
        job_id: The job identifier.
        db: Database session.

    Returns:
        True when the job is open; False when it is gone or already ended, so there is nothing to pack for.
    """
    orm_job = _get_open_job_for_update(job_id, db)
    if orm_job is None:
        return False
    orm_job.status = activity_ingestion_constants.IngestionJobStatus.PROCESSING.value
    orm_job.updated_at = func.now()
    db.flush()
    return True


def attach_bulk_archive(job_id: uuid.UUID, staged_key: str, files_total: int, db: Session) -> bool:
    """Stage recording the archive a bulk import will read, which any worker may now claim (not committed).

    Args:
        job_id: The job identifier.
        staged_key: Storage key of the staged archive.
        files_total: Importable files it holds.
        db: Database session.

    Returns:
        True when the archive was attached; False when the job is gone or already terminal (the
        stale-job reaper closed it while its folder was being packed), so nothing will read the archive.
    """
    orm_job = _get_open_job_for_update(job_id, db)
    if orm_job is None:
        return False
    orm_job.staged_key = staged_key
    orm_job.files_total = files_total
    orm_job.status = activity_ingestion_constants.IngestionJobStatus.PENDING.value
    orm_job.updated_at = func.now()
    db.flush()
    return True


def touch_job(job_id: uuid.UUID, db: Session) -> None:
    """Stage a sign of life on a job that has not finished (not committed).

    Args:
        job_id: The job identifier.
        db: Database session.
    """
    orm_job = _get_open_job_for_update(job_id, db)
    if orm_job is not None:
        orm_job.updated_at = func.now()
        db.flush()


def touch_claimed_job(job_id: uuid.UUID, db: Session, *, claim_token: uuid.UUID) -> None:
    """Stage a sign of life on a job the caller holds (not committed).

    Unlike :func:`touch_job`, which a folder import uses before it holds a claim, this one is fenced by the claim,
    so a worker whose job was taken over or closed learns it at once.

    Args:
        job_id: The job identifier.
        db: Database session.
        claim_token: The caller's claim on the job.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    orm_job = _get_claimed_job_for_update(job_id, claim_token, db)
    orm_job.updated_at = func.now()
    db.flush()


def record_refresh_progress(
    job_id: uuid.UUID,
    cursor: str,
    db: Session,
    *,
    claim_token: uuid.UUID,
    release: bool = False,
) -> None:
    """Stage a refresh's resume point (not committed).

    A checkpoint is progress, so it restarts the count of deferrals without progress.

    Args:
        job_id: The job identifier.
        cursor: The ISO datetime the next chunk of the window starts at.
        db: Database session.
        claim_token: The caller's claim on the job.
        release: Leave the job ``pending`` instead of ``processing``, so the continuation queued with this
            checkpoint can claim it.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    orm_job = _get_claimed_job_for_update(job_id, claim_token, db)
    orm_job.status = (
        activity_ingestion_constants.IngestionJobStatus.PENDING.value
        if release
        else activity_ingestion_constants.IngestionJobStatus.PROCESSING.value
    )
    orm_job.cursor = cursor
    orm_job.deferrals_without_progress = 0
    orm_job.updated_at = func.now()
    db.flush()


def record_bulk_progress(
    job_id: uuid.UUID,
    cursor: str | None,
    files_done: int,
    files_failed: int,
    files_skipped: int,
    rows_unmatched: int,
    failed_files: Sequence[activity_ingestion_contracts.FailedFile],
    db: Session,
    *,
    claim_token: uuid.UUID,
    release: bool = False,
) -> None:
    """Stage a bulk import's resume point and counters (not committed).

    Args:
        job_id: The job identifier.
        cursor: The last member handled.
        files_done: Files handled without error so far.
        files_failed: Files that could not be imported.
        files_skipped: Of ``files_done``, the files that added nothing because everything in them was already stored.
        rows_unmatched: Manifest rows of multisport groups that could not be placed on a leg.
        failed_files: The failed files, in order.
        db: Database session.
        claim_token: The caller's claim on the job.
        release: Leave the job ``pending`` instead of ``processing``, so the
            continuation queued with this checkpoint can claim it.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    orm_job = _get_claimed_job_for_update(job_id, claim_token, db)
    orm_job.status = (
        activity_ingestion_constants.IngestionJobStatus.PENDING.value
        if release
        else activity_ingestion_constants.IngestionJobStatus.PROCESSING.value
    )
    orm_job.cursor = cursor
    orm_job.files_done = files_done
    orm_job.files_failed = files_failed
    orm_job.files_skipped = files_skipped
    orm_job.rows_unmatched = rows_unmatched
    orm_job.failed_files = [dataclasses.asdict(failed) for failed in failed_files]
    orm_job.updated_at = func.now()
    db.flush()


def record_bulk_gear(
    job_id: uuid.UUID,
    imported: activity_ingestion_contracts.ImportedGear,
    db: Session,
    *,
    claim_token: uuid.UUID,
) -> None:
    """Stage what a bulk import's gear step did (not committed).

    Args:
        job_id: The job identifier.
        imported: The gear and components created and skipped.
        db: Database session, holding the gear the step staged.
        claim_token: The caller's claim on the job.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    orm_job = _get_claimed_job_for_update(job_id, claim_token, db)
    orm_job.gear_created = len(imported.gear_ids)
    orm_job.gear_skipped = imported.gear_skipped
    orm_job.components_created = len(imported.component_ids)
    orm_job.components_skipped = imported.components_skipped
    orm_job.updated_at = func.now()
    db.flush()


def record_bulk_health(
    job_id: uuid.UUID,
    imported: Sequence[activity_ingestion_contracts.ImportedHealth],
    db: Session,
    *,
    claim_token: uuid.UUID,
) -> None:
    """Stage what a bulk import's health step did (not committed).

    Args:
        job_id: The job identifier.
        imported: What it did with each kind of health record.
        db: Database session, holding the records the step staged.
        claim_token: The caller's claim on the job.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    orm_job = _get_claimed_job_for_update(job_id, claim_token, db)
    orm_job.health_records = [
        {
            "kind": health.kind.value,
            "created": len(health.created),
            "updated": len(health.updated),
            "unchanged": health.unchanged,
            "skipped": health.skipped,
            "files_failed": health.files_failed,
        }
        for health in imported
    ]
    orm_job.updated_at = func.now()
    db.flush()


def record_bulk_total(
    job_id: uuid.UUID, files_total: int, files_left_out: int, db: Session, *, claim_token: uuid.UUID
) -> None:
    """Stage the number of files and entries a bulk import imports and leaves out (not committed).

    Args:
        job_id: The job identifier.
        files_total: The archive's activity files, and the manifest's entries without a file.
        files_left_out: The archive's files that hold no activity.
        db: Database session.
        claim_token: The caller's claim on the job.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    orm_job = _get_claimed_job_for_update(job_id, claim_token, db)
    orm_job.files_total = files_total
    orm_job.files_left_out = files_left_out
    orm_job.updated_at = func.now()
    db.flush()


def mark_bulk_completed(
    job_id: uuid.UUID,
    cursor: str | None,
    files_done: int,
    files_failed: int,
    files_skipped: int,
    rows_unmatched: int,
    failed_files: Sequence[activity_ingestion_contracts.FailedFile],
    db: Session,
    *,
    claim_token: uuid.UUID,
) -> None:
    """Stage a bulk import as finished (not committed).

    A finished import with failed files is still ``completed``: the counters say
    how many, and each failed file was recorded as it happened.

    Args:
        job_id: The job identifier.
        cursor: The last member handled.
        files_done: Files handled without error.
        files_failed: Files that could not be imported.
        files_skipped: Of ``files_done``, the files that added nothing because everything in them was already stored.
        rows_unmatched: Manifest rows of multisport groups that could not be placed on a leg.
        failed_files: The failed files, in order.
        db: Database session.
        claim_token: The caller's claim on the job.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    orm_job = _get_claimed_job_for_update(job_id, claim_token, db)
    now = datetime.now(UTC)
    orm_job.status = activity_ingestion_constants.IngestionJobStatus.COMPLETED.value
    orm_job.error_code = None
    orm_job.cursor = cursor
    orm_job.files_done = files_done
    orm_job.files_failed = files_failed
    orm_job.files_skipped = files_skipped
    orm_job.rows_unmatched = rows_unmatched
    orm_job.failed_files = [dataclasses.asdict(failed) for failed in failed_files]
    orm_job.staged_key = None
    orm_job.updated_at = now
    orm_job.completed_at = now
    db.flush()


def mark_processing(job_id: uuid.UUID, db: Session, *, lease: timedelta) -> uuid.UUID | None:
    """Stage the claim of a job for execution (not committed).

    One conditional ``UPDATE``, so of two concurrent deliveries of the same job
    only one claims it. A job is claimable while it is ``pending`` or while its
    last claim is older than ``lease`` (the worker died or its lease expired); a
    job that reached a terminal state never is.

    Every claim stores a fresh token that the claimant's later writes must name.
    A worker whose expired claim was taken over still holds the old token, so its
    writes change nothing and raise ``JobClaimLostError``.

    Claim timestamps come from the database clock and the cutoff is derived from
    it, so replicas with skewed clocks agree on whether a claim has expired.

    Args:
        job_id: The job identifier.
        db: Database session.
        lease: A ``processing`` job last touched longer ago than this is treated
            as abandoned and may be claimed again.

    Returns:
        The claim token when this caller now owns the job, ``None`` when it is
        unknown, finished, or being worked on by someone else.
    """
    model = activity_ingestion_models.ActivityIngestionJob
    claim_token = uuid.uuid4()
    stale_before = db.scalars(select(func.now())).one() - lease
    stmt = (
        update(model)
        .where(
            model.id == job_id,
            model.completed_at.is_(None),
            or_(
                model.status == activity_ingestion_constants.IngestionJobStatus.PENDING.value,
                model.updated_at < stale_before,
            ),
        )
        .values(
            status=activity_ingestion_constants.IngestionJobStatus.PROCESSING.value,
            claim_token=claim_token,
            updated_at=func.now(),
        )
    )
    matched = core_database.rowcount(db, stmt)
    db.flush()
    return claim_token if matched == 1 else None


def get_claim_lapse(job_id: uuid.UUID, db: Session, *, lease: timedelta) -> datetime | None:
    """Return when the live claim on an open ``processing`` job runs out.

    That is the instant :func:`mark_processing` could take the job over, read on the database clock it judges the
    lease by.

    Args:
        job_id: The job identifier.
        db: Database session.
        lease: How long a claim stays valid after the job was last touched.

    Returns:
        The last touch plus ``lease``, or ``None`` when the job is unknown, finished, not ``processing`` or its claim
        has already run out.
    """
    model = activity_ingestion_models.ActivityIngestionJob
    return db.scalars(
        select(model.updated_at + lease).where(
            model.id == job_id,
            model.completed_at.is_(None),
            model.status == activity_ingestion_constants.IngestionJobStatus.PROCESSING.value,
            model.updated_at >= func.now() - lease,
        )
    ).one_or_none()


def release_job(job_id: uuid.UUID, db: Session, *, claim_token: uuid.UUID) -> None:
    """Stage returning a claimed job to ``pending`` so a retry can claim it (not committed).

    Args:
        job_id: The job identifier.
        db: Database session.
        claim_token: The caller's claim on the job.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    orm_job = _get_claimed_job_for_update(job_id, claim_token, db)
    orm_job.status = activity_ingestion_constants.IngestionJobStatus.PENDING.value
    orm_job.updated_at = func.now()
    db.flush()


def get_deferrals_without_progress(job_id: uuid.UUID, db: Session, *, claim_token: uuid.UUID) -> int:
    """Read under the row lock how many times in a row a claimed refresh was deferred without a checkpoint.

    Args:
        job_id: The job identifier.
        db: Database session.
        claim_token: The caller's claim on the job.

    Returns:
        The count; 0 once a checkpoint recorded progress.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    return _get_claimed_job_for_update(job_id, claim_token, db).deferrals_without_progress


def mark_deferred(job_id: uuid.UUID, wait: timedelta, db: Session, *, claim_token: uuid.UUID) -> None:
    """Stage a claimed refresh waiting until a provider's rate limit clears (not committed).

    The deferral counts one more toward the refresh's deferrals without progress.

    The refresh is due ``wait`` after the database clock's now, the clock :func:`release_due_deferred_jobs` judges it
    by, so a replica whose clock is ahead of or behind the database's neither lengthens nor shortens the wait.

    Args:
        job_id: The job identifier.
        wait: How long the refresh waits before it may run again.
        db: Database session.
        claim_token: The caller's claim on the job.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    orm_job = _get_claimed_job_for_update(job_id, claim_token, db)
    orm_job.status = activity_ingestion_constants.IngestionJobStatus.DEFERRED.value
    orm_job.retry_after = func.now() + wait
    orm_job.deferrals_without_progress += 1
    orm_job.updated_at = func.now()
    db.flush()


def defer_released_job(job_id: uuid.UUID, db: Session) -> bool:
    """Stage a released refresh as waiting for the next redispatch, with no rate limit to wait for (not committed).

    For a pass the in-process pool had no room to queue. The job keeps its cursor and claim, counts no deferral and
    has no ``retry_after``, so it reads as queued and is due at once.

    Args:
        job_id: The job identifier.
        db: Database session.

    Returns:
        ``True`` when the job was pending and is deferred; ``False`` when it is gone, ended or claimed again.
    """
    model = activity_ingestion_models.ActivityIngestionJob
    stmt = (
        update(model)
        .where(
            model.id == job_id,
            model.kind == activity_ingestion_constants.IngestionJobKind.REFRESH.value,
            model.completed_at.is_(None),
            model.status == activity_ingestion_constants.IngestionJobStatus.PENDING.value,
        )
        .values(
            status=activity_ingestion_constants.IngestionJobStatus.DEFERRED.value,
            retry_after=None,
            updated_at=func.now(),
        )
    )
    return core_database.rowcount(db, stmt) > 0


def release_due_deferred_jobs(limit: int, db: Session) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Stage returning deferred refreshes whose wait is over to ``pending`` (not committed).

    The due test uses the database clock, like :func:`mark_processing`, so replicas with skewed
    clocks agree on what is due. A refresh with no ``retry_after`` waits for no rate limit and is due
    at once (:func:`defer_released_job`). Rows another replica is releasing right now are skipped.

    Args:
        limit: The most jobs to release in one call.
        db: Database session.

    Returns:
        ``(job id, user id)`` for each job released, oldest wait first.
    """
    model = activity_ingestion_models.ActivityIngestionJob
    stmt = (
        select(model)
        .where(
            model.status == activity_ingestion_constants.IngestionJobStatus.DEFERRED.value,
            model.completed_at.is_(None),
            or_(model.retry_after.is_(None), model.retry_after <= func.now()),
        )
        .order_by(model.retry_after.nulls_first())
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    released: list[tuple[uuid.UUID, uuid.UUID]] = []
    for orm_job in db.scalars(stmt).all():
        orm_job.status = activity_ingestion_constants.IngestionJobStatus.PENDING.value
        orm_job.retry_after = None
        orm_job.updated_at = datetime.now(UTC)
        released.append((orm_job.id, orm_job.user_id))
    db.flush()
    return released


def mark_completed(job_id: uuid.UUID, activity_ids: list[uuid.UUID], db: Session, *, claim_token: uuid.UUID) -> None:
    """Stage a move of a job to the completed state and record what it created.

    Args:
        job_id: The job identifier.
        activity_ids: Ids of the activities the import created.
        db: Database session.
        claim_token: The caller's claim on the job.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    orm_job = _get_claimed_job_for_update(job_id, claim_token, db)
    now = datetime.now(UTC)
    orm_job.status = activity_ingestion_constants.IngestionJobStatus.COMPLETED.value
    orm_job.activity_ids = [str(activity_id) for activity_id in activity_ids]
    orm_job.error_code = None
    orm_job.staged_key = None
    orm_job.updated_at = now
    orm_job.completed_at = now
    db.flush()


def _fail(
    orm_job: activity_ingestion_models.ActivityIngestionJob,
    error_code: activity_ingestion_constants.IngestionJobErrorCode,
    now: datetime,
) -> None:
    """Move a loaded job row to the failed state."""
    orm_job.status = activity_ingestion_constants.IngestionJobStatus.FAILED.value
    orm_job.error_code = error_code.value
    orm_job.staged_key = None
    orm_job.updated_at = now
    orm_job.completed_at = now


def mark_failed(
    job_id: uuid.UUID,
    error_code: activity_ingestion_constants.IngestionJobErrorCode,
    db: Session,
    *,
    claim_token: uuid.UUID | None = None,
) -> tuple[uuid.UUID, activity_ingestion_constants.IngestionJobKind] | None:
    """Stage a move of a job to the failed state with a sanitized reason.

    Args:
        job_id: The job identifier.
        error_code: Sanitized failure reason shown to the owner.
        db: Database session.
        claim_token: The caller's claim on the job, when a worker holding it fails it. ``None`` closes a job the
            caller does not hold: one the runner dead-lettered, the pool turned away or that never got its archive.

    Returns:
        The owner's user id and the job's kind, or ``None`` when an unclaimed close finds the job unknown or
        already terminal (nothing changed).

    Raises:
        JobClaimLostError: When ``claim_token`` is given and the caller no longer holds the job.
    """
    orm_job = (
        _get_claimed_job_for_update(job_id, claim_token, db)
        if claim_token is not None
        else _get_open_job_for_update(job_id, db)
    )
    if orm_job is None:
        return None
    _fail(orm_job, error_code, datetime.now(UTC))
    db.flush()
    return orm_job.user_id, activity_ingestion_constants.IngestionJobKind(orm_job.kind)


def fail_jobs_idle_since(
    cutoff: datetime,
    error_code: activity_ingestion_constants.IngestionJobErrorCode,
    limit: int,
    db: Session,
    *,
    unstaged_bulk_cutoff: datetime | None = None,
) -> list[tuple[uuid.UUID, str | None]]:
    """Stage the failure of up to ``limit`` non-terminal jobs that have not changed state since a cutoff.

    Args:
        cutoff: Pending or processing jobs last updated before this are failed; deferred ones are not.
        error_code: Sanitized failure reason shown to the owner.
        limit: The most jobs to fail in one call; a failed job no longer matches, so the caller repeats
            until fewer than ``limit`` come back.
        db: Database session.
        unstaged_bulk_cutoff: A bulk import still packing its folder (running with no staged archive yet) is
            failed when last updated before this, which may be later than ``cutoff``: the packing node
            touches the job while it works, so a quiet one has been lost. One still waiting for a worker is
            quiet too, so ``cutoff`` applies to it.

    Returns:
        ``(job id, staged key)`` for each failed job; the key is the staged upload
        the job still held, or ``None``.
    """
    # A deferred refresh is waiting on purpose, possibly for a day, so it is not idle.
    stmt = select(activity_ingestion_models.ActivityIngestionJob).where(
        activity_ingestion_models.ActivityIngestionJob.completed_at.is_(None),
        activity_ingestion_models.ActivityIngestionJob.status
        != activity_ingestion_constants.IngestionJobStatus.DEFERRED.value,
    )
    idle = activity_ingestion_models.ActivityIngestionJob.updated_at < cutoff
    if unstaged_bulk_cutoff is not None:
        idle = or_(
            idle,
            and_(
                activity_ingestion_models.ActivityIngestionJob.kind
                == activity_ingestion_constants.IngestionJobKind.BULK_IMPORT.value,
                activity_ingestion_models.ActivityIngestionJob.status
                == activity_ingestion_constants.IngestionJobStatus.PROCESSING.value,
                activity_ingestion_models.ActivityIngestionJob.staged_key.is_(None),
                activity_ingestion_models.ActivityIngestionJob.updated_at < unstaged_bulk_cutoff,
            ),
        )
    stmt = stmt.where(idle)
    # Rows a worker is writing right now are skipped: they are not idle, and
    # failing them would overwrite the outcome the worker is about to commit.
    stmt = stmt.limit(limit).with_for_update(skip_locked=True)
    now = datetime.now(UTC)
    failed: list[tuple[uuid.UUID, str | None]] = []
    for orm_job in db.scalars(stmt).all():
        failed.append((orm_job.id, orm_job.staged_key))
        _fail(orm_job, error_code, now)
    db.flush()
    return failed


def fail_open_default_refresh_jobs(error_code: activity_ingestion_constants.IngestionJobErrorCode, db: Session) -> int:
    """Stage the failure of every default-window refresh that is still pending or processing (not committed).

    A deferred refresh is left alone: it waits in the row, not in a worker's memory. So is a date-range
    refresh: the next scheduled refresh does not cover it, and its row holds the cursor it resumes from.

    Args:
        error_code: Sanitized failure reason shown to the owner.
        db: Database session.

    Returns:
        The number of jobs failed.
    """
    model = activity_ingestion_models.ActivityIngestionJob
    now = datetime.now(UTC)
    stmt = (
        update(model)
        .where(
            model.kind == activity_ingestion_constants.IngestionJobKind.REFRESH.value,
            model.window_start.is_(None),
            model.completed_at.is_(None),
            model.status.in_(
                (
                    activity_ingestion_constants.IngestionJobStatus.PENDING.value,
                    activity_ingestion_constants.IngestionJobStatus.PROCESSING.value,
                )
            ),
        )
        .values(
            status=activity_ingestion_constants.IngestionJobStatus.FAILED.value,
            error_code=error_code.value,
            updated_at=now,
            completed_at=now,
        )
    )
    return core_database.rowcount(db, stmt)


def _resumable(model: type[activity_ingestion_models.ActivityIngestionJob]) -> ColumnElement[bool]:
    """The jobs a restart can run again: uploads, bulk imports and windowed range refreshes."""
    return or_(
        model.kind.in_(
            (
                activity_ingestion_constants.IngestionJobKind.UPLOAD.value,
                activity_ingestion_constants.IngestionJobKind.BULK_IMPORT.value,
            )
        ),
        and_(
            model.kind == activity_ingestion_constants.IngestionJobKind.REFRESH.value,
            model.window_start.is_not(None),
        ),
    )


def release_processing_jobs(db: Session) -> None:
    """Stage returning every claimed upload, bulk import and date-range refresh to ``pending``.

    For a process that is the only owner of its jobs, so a ``processing`` row is one whose worker died with
    the previous process. A deferred range refresh is not returned: it waits for its rate limit to clear and
    is queued again then. A default-window refresh is not returned: the next scheduled refresh covers its
    window. The change is not committed.

    Args:
        db: Database session.
    """
    model = activity_ingestion_models.ActivityIngestionJob
    db.execute(
        update(model)
        .where(
            _resumable(model),
            model.completed_at.is_(None),
            model.status == activity_ingestion_constants.IngestionJobStatus.PROCESSING.value,
        )
        .values(status=activity_ingestion_constants.IngestionJobStatus.PENDING.value, updated_at=func.now())
    )


def list_open_resumable_jobs(
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
    db: Session,
) -> list[activity_ingestion_contracts.OpenResumableJob]:
    """List one page of the open upload, bulk-import and range-refresh jobs, oldest first by ``(created_at, id)``.

    A deferred range refresh is not listed: it waits for its rate limit to clear and is queued again then. A
    default-window refresh is not listed: the next scheduled refresh covers its window.

    Args:
        after: Only jobs strictly newer than this ``(created_at, id)`` position, or ``None`` from the oldest.
        limit: The most jobs to return.
        db: Database session.

    Returns:
        At most ``limit`` jobs with their keyset position. A range refresh has no staged key.
    """
    model = activity_ingestion_models.ActivityIngestionJob
    stmt = (
        select(model.id, model.kind, model.staged_key, model.created_at)
        .where(
            _resumable(model),
            model.completed_at.is_(None),
            model.status == activity_ingestion_constants.IngestionJobStatus.PENDING.value,
        )
        .order_by(model.created_at, model.id)
        .limit(limit)
    )
    if after is not None:
        stmt = stmt.where(tuple_(model.created_at, model.id) > after)
    return [
        activity_ingestion_contracts.OpenResumableJob(
            id=row.id,
            kind=activity_ingestion_constants.IngestionJobKind(row.kind),
            staged_key=row.staged_key,
            created_at=row.created_at,
        )
        for row in db.execute(stmt)
    ]


def get_referenced_staged_keys(staged_keys: Sequence[str], db: Session) -> set[str]:
    """Return which of the given staged-upload keys a job row still names.

    Args:
        staged_keys: Candidate staged-upload keys.
        db: Database session.

    Returns:
        The subset that some job references.
    """
    if not staged_keys:
        return set()
    stmt = select(activity_ingestion_models.ActivityIngestionJob.staged_key).where(
        activity_ingestion_models.ActivityIngestionJob.staged_key.in_(staged_keys)
    )
    return {key for key in db.scalars(stmt).all() if key is not None}


def delete_pending_job(job_id: uuid.UUID, db: Session) -> bool:
    """Stage the deletion of a job nobody has started (not committed).

    Args:
        job_id: The job identifier.
        db: Database session.

    Returns:
        ``True`` when the job was pending and is deleted; ``False`` when it is gone or already started.
    """
    model = activity_ingestion_models.ActivityIngestionJob
    stmt = delete(model).where(
        model.id == job_id,
        model.status == activity_ingestion_constants.IngestionJobStatus.PENDING.value,
        model.claim_token.is_(None),
    )
    return core_database.rowcount(db, stmt) > 0


def delete_jobs_before(cutoff: datetime, db: Session) -> int:
    """Stage the deletion of terminal ingestion jobs older than a cutoff.

    Args:
        cutoff: Jobs that reached a terminal state before this are removed.
        db: Database session.

    Returns:
        Number of rows deleted.
    """
    stmt = delete(activity_ingestion_models.ActivityIngestionJob).where(
        activity_ingestion_models.ActivityIngestionJob.completed_at.is_not(None),
        activity_ingestion_models.ActivityIngestionJob.completed_at < cutoff,
    )
    matched = core_database.rowcount(db, stmt)
    db.flush()
    return matched
