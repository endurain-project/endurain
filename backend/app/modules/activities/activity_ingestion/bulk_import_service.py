"""Bulk import: one job over one staged archive, worked through in batches.

A bulk import is a ZIP of activity files, either uploaded or built from a folder the
user dropped files into on the server. The archive is staged in the platform
``StorageProvider`` and one job row tracks it, so the request that starts an import
does constant work however many files it holds, and any worker can run it.

The job is processed in short batches rather than as one long task. Each batch
imports files until a time or count budget is spent and records how far it got on the
job row. A batch that leaves files over reports it to its caller, and the durable
subscriber ends the pass with ``ContinueJob`` so the same job runs the next batch.
A large import therefore interleaves with everyone else's work instead of holding a
worker, never outlives a job lease, and resumes from its cursor after a crash. Importing a file is idempotent
(the file's hash is its source), so a batch that is repeated after a crash costs
nothing but time.

Without durable jobs there is no queue to yield to, so the same batch runs once with
no budget on the in-process pool.

Provider exports register a :class:`BulkImportFormat`; this module names none.
"""

import contextlib
import lzma
import os
import tempfile
import threading
import time
import uuid
import zipfile
import zlib
from collections.abc import Generator

import jasil.audit as jasil_audit
import jasil.providers as platform_providers
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

import core.config as core_config
import core.database as core_database
import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import core.hashing as core_hashing
import core.local_pool as core_local_pool
import core.logger as core_logger
import modules.activities.activity_ingestion.audit_actions as activity_ingestion_audit_actions
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.activities.activity_ingestion.crud as activity_ingestion_crud
import modules.activities.activity_ingestion.dispatch_service as activity_ingestion_dispatch_service
import modules.activities.activity_ingestion.event_publishers as activity_ingestion_event_publishers
import modules.activities.activity_ingestion.pipeline_service as activity_ingestion_pipeline_service
import modules.activities.activity_ingestion.provider_registry as activity_ingestion_provider_registry
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.activities.activity_ingestion.service as activity_ingestion_service
import modules.activities.activity_ingestion.staging as activity_ingestion_staging
import modules.activities.activity_ingestion.upload_entry_service as activity_ingestion_upload_entry_service

logger = core_logger.get_logger(__name__)

GENERIC_FORMAT_NAME = "generic"

#: Domain errors that mean the server, not the user's file, failed.
_OPERATOR_ERRORS = (
    core_exceptions.ProcessingError,
    core_exceptions.ServiceUnavailableError,
    core_exceptions.DependencyFailedError,
    core_exceptions.UpstreamError,
)

#: Failures of the database or the storage backend, not of one file: a batch that meets one is retried.
_OUTAGE_ERRORS = (OperationalError, InterfaceError, platform_providers.StorageBackendUnavailableError)

#: What reading a damaged, unsupported or encrypted archive member raises besides ``DomainError``
#: (``RuntimeError`` is an encrypted member, and the base of ``StorageBackendUnavailableError``).
_UNREADABLE_MEMBER_ERRORS = (
    zipfile.BadZipFile,
    zlib.error,
    lzma.LZMAError,
    EOFError,
    NotImplementedError,
    RuntimeError,
)

_ARCHIVE_KEY_PREFIX = "bulk-"

# One batch: stop at whichever comes first. The time budget is a fraction of the
# job lease, so a batch can never be mistaken for a dead worker.
_BATCH_MAX_FILES = 200
_PROGRESS_EVERY_FILES = 10

# While a folder is packed and staged, the job is touched this often. The stale-job reaper fails a
# folder import that has been quiet for longer than a few of these, so it must stay well below that.
_HEARTBEAT_SECONDS = 60.0


@contextlib.contextmanager
def _heartbeat(job_id: uuid.UUID) -> Generator[None]:
    """Keep a job's ``updated_at`` fresh on a background thread while the body runs.

    A folder import has no batch checkpoints while it is packed, so this is what tells the stale-job
    reaper the node is alive. A touch that fails is logged and retried at the next beat.

    Args:
        job_id: The job to keep alive.

    Yields:
        Nothing; the beat stops when the block exits.
    """
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(_HEARTBEAT_SECONDS):
            try:
                with core_database.SessionLocal() as db:
                    activity_ingestion_crud.touch_job(job_id, db)
                    db.commit()
            except SQLAlchemyError as err:
                logger.warning(
                    "Could not touch a bulk import that is being packed",
                    exc_info=err,
                    extra=core_logger.context(job_id=job_id),
                )

    thread = threading.Thread(target=beat, name=f"bulk-import-heartbeat-{job_id}", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def is_activity_file_member(member_name: str) -> bool:
    """Whether an archive member is an activity file of a supported format.

    Args:
        member_name: The member's ``/``-separated path inside the archive.

    Returns:
        True for a file with a supported extension that is not hidden or operating-system metadata.
    """
    base = os.path.basename(member_name)
    if not base or base.startswith(".") or member_name.startswith("__MACOSX/"):
        return False
    return os.path.splitext(base)[1].lower() in core_config.SUPPORTED_FILE_FORMATS


def _generic_format() -> activity_ingestion_contracts.BulkImportFormat:
    """Build the built-in format: every supported file, no manifest.

    Returns:
        The generic format.
    """
    return activity_ingestion_contracts.BulkImportFormat(
        name=GENERIC_FORMAT_NAME,
        is_activity_member=is_activity_file_member,
        is_export_member=is_activity_file_member,
        drop_directory=core_config.bulk_import_dir_for,
        build_source=lambda user_id, _read_member, _member_names: activity_ingestion_contracts.BulkImportSource(
            user_id=user_id
        ),
    )


def resolve_format(name: str) -> activity_ingestion_contracts.BulkImportFormat:
    """Return the bulk-import format registered under a name.

    Args:
        name: The format identifier a client selected.

    Returns:
        The format.

    Raises:
        InvalidInputError: When no such format is registered in this process.
    """
    if name == GENERIC_FORMAT_NAME:
        return _generic_format()
    found = activity_ingestion_provider_registry.get_bulk_format(name)
    if found is None:
        raise core_exceptions.InvalidInputError("Unknown bulk import source")
    return found


def _archive_key(job_id: uuid.UUID) -> str:
    """Return the staged-upload key a job's archive is held under.

    Args:
        job_id: The bulk-import job.

    Returns:
        The key, in the staged-upload namespace so the stale-job reaper and the
        staged-blob sweep cover it like any other staged upload.
    """
    return f"{_ARCHIVE_KEY_PREFIX}{job_id}.zip"


def _already_running(running_id: uuid.UUID | None) -> core_exceptions.ConflictError:
    """Build the refusal of a second bulk import, naming the one that is running.

    Args:
        running_id: The running import's job id, or ``None`` when it finished after the refusal was decided.

    Returns:
        A conflict that carries the running job's id, or a plain one without an id.
    """
    detail = "A bulk import is already running"
    if running_id is None:
        return core_exceptions.ConflictError(detail)
    return core_exceptions.JobAlreadyRunningError(detail, job_id=running_id)


def _ensure_none_running(user_id: uuid.UUID, db: Session) -> None:
    """Refuse a second bulk import while the user has one running.

    Args:
        user_id: The requesting user.
        db: Database session.

    Raises:
        ConflictError: When an import is already running; it names the running job.
    """
    running_id = activity_ingestion_crud.get_active_bulk_import_job_id(user_id, db)
    if running_id is not None:
        raise _already_running(running_id)


def _stage_import_request(
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    source: activity_ingestion_audit_actions.BulkImportOrigin,
    file_count: int | None,
    db: Session,
) -> None:
    """Stage the audit row of a bulk import request in the transaction that queues the job.

    Args:
        job_id: The queued bulk-import job.
        user_id: The importing user.
        source: Where the files come from.
        file_count: How many importable files were found, or None when it is not known yet.
        db: The session holding the staged job row.
    """
    jasil_audit.stage(
        db,
        activity_ingestion_audit_actions.IMPORT_REQUEST,
        target_type="activity_ingestion_job",
        target_id=str(job_id),
        target_owner_id=str(user_id),
        details=activity_ingestion_audit_actions.ImportRequestDetails(source=source, file_count=file_count),
    )


def _request_fingerprint(archive_path: str, source: str) -> str:
    """Fingerprint a bulk import request: the archive's bytes and the layout they are read as.

    The same archive read as another source is another import, so a reused key must not replay it.

    Args:
        archive_path: The received archive on local disk.
        source: The archive format the request names.

    Returns:
        A hex SHA-256 digest.
    """
    digest = core_file_uploads.sha256_file(archive_path)
    return core_hashing.sha256_hex(f"{source}:{digest}")


def accept_archive(
    user_id: uuid.UUID,
    filename: str | None,
    save_upload: activity_ingestion_upload_entry_service.UploadSaver,
    source: str,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    db: Session,
    *,
    idempotency_key: str | None = None,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Stage an uploaded archive and queue it for import.

    The request validates the archive's shape from its directory listing only; no
    member is read. The import itself runs on a worker.

    When the caller supplies an ``Idempotency-Key``, a replay of the same archive and source returns the
    original job in whatever state it has now, even while that import is the one running, and the same
    key with a different archive or source is refused. A key is kept for as long as its job row is.

    Args:
        user_id: The importing user.
        filename: The client-supplied filename.
        save_upload: Validates the request's upload and streams it to local disk.
        source: The archive format to read (``generic`` or a provider export).
        storage: The blob-storage provider the archive is staged in.
        isolation: The isolation provider the archive's files are parsed on.
        db: Database session.
        idempotency_key: Client-supplied key identifying this request.

    Returns:
        The accepted import, in the pending state, or the import the same key was accepted with before.

    Raises:
        InvalidInputError: For an unknown source, a non-ZIP name or an archive
            with nothing importable.
        IdempotencyKeyReusedError: When the key was already used for a different archive.
        ConflictError: When the user already has an import running.
        DomainError: When the shared upload validators or the archive caps reject it.
        PoolFullError: On the local profile, when the in-process pool is full.
    """
    activity_ingestion_dispatch_service.require_capacity()
    bulk_format = resolve_format(source)
    if filename is None or os.path.splitext(filename)[1].lower() != ".zip":
        raise core_exceptions.InvalidInputError("A bulk import takes a .zip archive")
    # A repeat of a request that is the running import must be answered with that import, so the running import
    # is refused only when no job holds the key. The running import is read first: each statement sees what was
    # committed before it began, so a job the running read sees is one the key lookup sees too, and a repeat whose
    # original commits between the two reads is still answered with it. Whether it is a repeat is decided once the
    # archive is read.
    running_id = activity_ingestion_crud.get_active_bulk_import_job_id(user_id, db)
    prior = (
        activity_ingestion_crud.get_job_for_idempotency(
            idempotency_key, user_id, activity_ingestion_constants.IngestionJobKind.BULK_IMPORT, db
        )
        if idempotency_key
        else None
    )
    if prior is None and running_id is not None:
        raise _already_running(running_id)
    # The check read, which holds a pooled connection until the transaction ends; the archive can be
    # 500 MiB, so staging it must not keep that connection.
    db.commit()

    incoming_path = save_upload(
        kind=core_file_uploads.UploadKind.ZIP,
        upload_dir=core_config.FILES_UPLOAD_INCOMING_DIR,
        filename=f"{uuid.uuid4().hex}.zip",
    )
    job_id = uuid.uuid4()
    key = _archive_key(job_id)
    try:
        fingerprint = _request_fingerprint(incoming_path, bulk_format.name) if idempotency_key else None
        if prior is not None:
            activity_ingestion_service.require_same_request(prior[1], fingerprint)
            logger.info(
                "Replayed bulk import returned the original job",
                extra=core_logger.context(user_id=user_id, job_id=prior[0].id),
            )
            return prior[0]
        members = core_file_uploads.list_zip_members(incoming_path)
        files_total = sum(1 for member in members if bulk_format.is_activity_member(member.name))
        if files_total == 0:
            raise core_exceptions.InvalidInputError("The archive contains no importable files")
        with open(incoming_path, "rb") as handle:
            storage.save_stream(
                activity_ingestion_upload_entry_service.UPLOAD_STAGING_STORAGE_AREA,
                activity_ingestion_upload_entry_service.upload_staging_storage_key(key),
                handle,
            )
    finally:
        core_file_uploads.remove_files([incoming_path])

    try:
        activity_ingestion_crud.create_ingestion_job(
            job_id,
            user_id,
            activity_ingestion_constants.IngestionJobKind.BULK_IMPORT,
            db,
            filename=filename,
            staged_key=key,
            import_source=bulk_format.name,
            files_total=files_total,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        _stage_import_request(
            job_id, user_id, activity_ingestion_audit_actions.BulkImportOrigin.ARCHIVE, files_total, db
        )
        activity_ingestion_dispatch_service.commit_or_publish(
            db,
            publish=lambda commit: activity_ingestion_event_publishers.publish_bulk_import_continue(
                job_id, user_id, db, commit=commit
            ),
        )
    except IntegrityError as err:
        # Two requests passed the check above together; the unique index on the key, or the one on the
        # running import, decides which one runs.
        db.rollback()
        activity_ingestion_upload_entry_service.discard_staged_upload(key, storage)
        raced = (
            activity_ingestion_crud.get_job_for_idempotency(
                idempotency_key, user_id, activity_ingestion_constants.IngestionJobKind.BULK_IMPORT, db
            )
            if idempotency_key
            else None
        )
        if raced is not None:
            activity_ingestion_service.require_same_request(raced[1], fingerprint)
            return raced[0]
        raise _already_running(activity_ingestion_crud.get_active_bulk_import_job_id(user_id, db)) from err
    except Exception:
        activity_ingestion_upload_entry_service.discard_staged_upload(key, storage)
        raise

    activity_ingestion_service.run_in_background_or_fail(run_bulk_import_job, job_id, storage, isolation)
    logger.info(
        "Bulk import accepted",
        extra=core_logger.context(console=True, user_id=user_id, job_id=job_id, files=files_total),
    )
    return _job_view(job_id, user_id, db)


def start_from_directory(
    user_id: uuid.UUID,
    source: str,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    db: Session,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Queue an import of the files in the user's server-side import folder.

    The request only checks the folder holds something importable and records the
    job. Packing the folder into an archive and staging it needs the folder, which
    only this node can see, so that runs on this node's in-process pool in every
    profile; everything after it is node-independent.

    Args:
        user_id: The importing user.
        source: The archive format the folder holds.
        storage: The blob-storage provider.
        isolation: The isolation provider the folder's files are parsed on.
        db: Database session.

    Returns:
        The accepted import, in the pending state.

    Raises:
        InvalidInputError: For an unknown source or an empty folder.
        ConflictError: When the user already has an import running.
        PoolFullError: When the in-process pool is full.
    """
    activity_ingestion_dispatch_service.require_node_capacity()
    bulk_format = resolve_format(source)
    _ensure_none_running(user_id, db)
    directory = bulk_format.drop_directory(user_id)
    os.makedirs(directory, exist_ok=True)
    if not _folder_has_importable_file(directory, bulk_format):
        raise core_exceptions.InvalidInputError("There is nothing to import in your import folder")

    job_id = uuid.uuid4()
    try:
        activity_ingestion_crud.create_ingestion_job(
            job_id,
            user_id,
            activity_ingestion_constants.IngestionJobKind.BULK_IMPORT,
            db,
            import_source=bulk_format.name,
        )
        _stage_import_request(
            job_id, user_id, activity_ingestion_audit_actions.BulkImportOrigin.SERVER_DIRECTORY, None, db
        )
        db.commit()
    except IntegrityError as err:
        db.rollback()
        raise _already_running(activity_ingestion_crud.get_active_bulk_import_job_id(user_id, db)) from err

    try:
        activity_ingestion_dispatch_service.run_on_this_node(
            feed_archive_from_directory, job_id, user_id, bulk_format.name, directory, storage, isolation
        )
    except core_local_pool.PoolFullError:
        activity_ingestion_service.fail_ingestion_job(
            job_id, activity_ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED, storage
        )
        raise
    logger.info(
        "Bulk import from the import folder accepted",
        extra=core_logger.context(console=True, user_id=user_id, job_id=job_id),
    )
    return _job_view(job_id, user_id, db)


def _folder_has_importable_file(directory: str, bulk_format: activity_ingestion_contracts.BulkImportFormat) -> bool:
    """Whether a folder holds at least one activity file of the format.

    Args:
        directory: The user's import folder.
        bulk_format: The format deciding what counts.

    Returns:
        True as soon as one is found.
    """
    for root, _dirs, files in os.walk(directory, followlinks=False):
        for name in files:
            relative = os.path.relpath(os.path.join(root, name), directory).replace(os.sep, "/")
            if bulk_format.is_activity_member(relative):
                return True
    return False


def feed_archive_from_directory(
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    source: str,
    directory: str,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> None:
    """Pack a user's import folder into the job's archive, stage it, and start it.

    The originals are removed only once the job that owns the staged archive is
    committed, so a failure leaves the user's files where they put them. The folder
    is checked to be an export of its format before it is staged, so a folder the
    format refuses fails the job with the format's reason and keeps the files too.

    Args:
        job_id: The bulk-import job to attach the archive to.
        user_id: The importing user.
        source: The archive format the folder holds.
        directory: The folder to pack.
        storage: The blob-storage provider.
        isolation: The isolation provider the folder's files are parsed on.
    """
    packed: list[str] = []
    try:
        with _heartbeat(job_id):
            bulk_format = resolve_format(source)
            key = _archive_key(job_id)
            with tempfile.TemporaryDirectory(prefix="bulk-import-pack-") as work_dir:
                archive_path = os.path.join(work_dir, "import.zip")
                files_total = _pack_directory(directory, archive_path, bulk_format, packed)
                members = {member.name: member for member in core_file_uploads.list_zip_members(archive_path)}
                # Raises when the folder is not an export of its format, while the user's files are still theirs.
                with zipfile.ZipFile(archive_path) as archive:
                    bulk_format.build_source(user_id, _member_reader(archive, members), members)
                with open(archive_path, "rb") as handle:
                    storage.save_stream(
                        activity_ingestion_upload_entry_service.UPLOAD_STAGING_STORAGE_AREA,
                        activity_ingestion_upload_entry_service.upload_staging_storage_key(key),
                        handle,
                    )
            with core_database.SessionLocal() as db:
                if not activity_ingestion_crud.attach_bulk_archive(job_id, key, files_total, db):
                    # The reaper closed the job while the folder was packed: nothing will read the archive, and
                    # the user's files stay where they put them.
                    activity_ingestion_upload_entry_service.discard_staged_upload(key, storage)
                    logger.warning(
                        "Bulk import folder was packed after its job was closed; the files were left in place",
                        extra=core_logger.context(user_id=user_id, job_id=job_id),
                    )
                    return
                activity_ingestion_dispatch_service.commit_or_publish(
                    db,
                    publish=lambda commit: activity_ingestion_event_publishers.publish_bulk_import_continue(
                        job_id, user_id, db, commit=commit
                    ),
                )
    except Exception as err:
        _log_bulk_failure("Could not stage the bulk import folder", err, user_id=user_id, job_id=job_id)
        activity_ingestion_service.fail_ingestion_job(
            job_id, activity_ingestion_service.error_code_for(err), storage, _archive_key(job_id)
        )
        return

    # Only now does the staged archive own the files, so consuming them is safe.
    for path in packed:
        try:
            os.remove(path)
        except OSError as err:
            logger.warning(
                "Bulk import: staged a file but could not remove the original",
                exc_info=err,
                extra=core_logger.context(console=True, user_id=user_id, file=os.path.basename(path)),
            )

    if not activity_ingestion_dispatch_service.worker_retries():
        run_bulk_import_job(job_id, storage, isolation)


def _pack_directory(
    directory: str,
    archive_path: str,
    bulk_format: activity_ingestion_contracts.BulkImportFormat,
    packed: list[str],
) -> int:
    """Zip the export's files in a folder, refusing links and anything outside it.

    Args:
        directory: The folder to pack.
        archive_path: Where to write the archive.
        bulk_format: The format deciding which members count as activity files.
        packed: Receives the absolute path of every file written.

    Returns:
        The number of importable files packed.

    Raises:
        PayloadTooLargeError: When the folder exceeds the archive caps.
    """
    base = os.path.realpath(directory)
    total_bytes = 0
    importable = 0
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for root, _dirs, files in os.walk(directory, followlinks=False):
            for name in sorted(files):
                path = os.path.join(root, name)
                # A symlink would import whatever it points at, anywhere on the
                # server; only entries that resolve to themselves inside the
                # folder are packed.
                if os.path.islink(path) or os.path.realpath(path) != os.path.join(
                    base, os.path.relpath(path, directory)
                ):
                    continue
                relative = os.path.relpath(path, directory).replace(os.sep, "/")
                if not bulk_format.is_export_member(relative):
                    continue
                total_bytes += os.path.getsize(path)
                if total_bytes > core_file_uploads.MAX_ARCHIVE_UNCOMPRESSED_BYTES or len(packed) >= (
                    core_file_uploads.MAX_ARCHIVE_MEMBERS
                ):
                    raise core_exceptions.PayloadTooLargeError("The import folder is too large for one import")
                archive.write(path, arcname=relative)
                packed.append(path)
                if bulk_format.is_activity_member(relative):
                    importable += 1
    return importable


def _job_view(job_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Read an accepted job back for the response.

    Args:
        job_id: The job identifier.
        user_id: The owner.
        db: Database session.

    Returns:
        The job's read view.
    """
    job = activity_ingestion_crud.get_ingestion_job(job_id, user_id, db)
    if job is None:
        raise core_exceptions.ProcessingError()
    return job


def run_bulk_import_job(
    job_id: uuid.UUID, storage: platform_providers.StorageProvider, isolation: platform_providers.IsolationProvider
) -> bool:
    """Work one batch of a bulk import, recording the outcome on the job row.

    The job body for both executors. On the durable profile a batch that leaves
    files over has recorded its progress and released the job, and returns True so
    the caller can run the next batch; otherwise the single unbudgeted pass finishes
    the import. A batch whose claim another worker took over stops without writing
    to the job (:func:`activity_ingestion_service.stop_on_lost_claim`).

    Args:
        job_id: The ``activity_ingestion_jobs`` row to continue.
        storage: The blob-storage provider the archive is staged in.
        isolation: The isolation provider the archive's files are parsed on.

    Returns:
        True when the batch stopped at its budget with files left to import.

    Raises:
        ClaimHeldError: When an earlier run's claim on the job has not run out
            (:func:`activity_ingestion_service.claim_job`).
        Exception: Whatever the batch raised, so the durable runner can retry.
    """
    with core_database.SessionLocal() as db:
        state = activity_ingestion_crud.get_bulk_import_state(job_id, db)
        if state is None or state.finished:
            logger.debug("Skipping a bulk import that is unknown or finished", extra=core_logger.context(job_id=job_id))
            return False
        staged_key = state.staged_key
        if staged_key is None:
            # The folder is still being packed; the continuation is queued once it is.
            return False
        claim_token = activity_ingestion_service.claim_job(job_id, db)
        if claim_token is None:
            logger.debug(
                "Skipping a bulk import batch that is claimed elsewhere", extra=core_logger.context(job_id=job_id)
            )
            return False
        db.commit()

    with activity_ingestion_service.stop_on_lost_claim(job_id):
        try:
            return _run_batch(job_id, state, staged_key, claim_token, storage, isolation)
        except core_exceptions.JobClaimLostError:
            # The job is another worker's now, so this one neither fails nor releases it.
            raise
        except Exception:
            if not activity_ingestion_dispatch_service.worker_retries():
                activity_ingestion_service.fail_ingestion_job(
                    job_id,
                    activity_ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED,
                    storage,
                    claim_token=claim_token,
                )
            else:
                activity_ingestion_service.release_ingestion_job(job_id, claim_token)
            raise
    return False


def _batch_budget() -> tuple[int, float | None]:
    """Return the file and time budget of one batch for the active profile.

    Returns:
        ``(max_files, seconds)``; ``seconds`` is ``None`` when nothing re-queues a
        batch, so it has to run to the end.
    """
    if not activity_ingestion_dispatch_service.worker_retries():
        return 10**9, None
    return _BATCH_MAX_FILES, core_config.durable_pass_seconds()


def _run_batch(
    job_id: uuid.UUID,
    state: activity_ingestion_contracts.BulkImportState,
    staged_key: str,
    claim_token: uuid.UUID,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> bool:
    """Import files from the claimed job's archive until the batch budget is spent.

    Args:
        job_id: The job to continue.
        state: The job's resume state, read when it was claimed.
        staged_key: The storage key of the job's archive.
        claim_token: The caller's claim on the job.
        storage: The blob-storage provider.
        isolation: The isolation provider the files are parsed on.

    Returns:
        True when files are left over after a checkpoint; False when the import ended.

    Raises:
        JobClaimLostError: When another worker claimed the job, or it was closed, while the batch ran.
    """
    try:
        bulk_format = resolve_format(state.import_source)
    except core_exceptions.InvalidInputError:
        activity_ingestion_service.fail_ingestion_job(
            job_id,
            activity_ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED,
            storage,
            staged_key,
            claim_token=claim_token,
        )
        return False

    max_files, seconds = _batch_budget()
    deadline = None if seconds is None else time.monotonic() + seconds

    with tempfile.TemporaryDirectory(prefix="bulk-import-") as work_dir:
        archive_path = os.path.join(work_dir, "archive.zip")
        if not activity_ingestion_staging.copy_blob_to_path(
            activity_ingestion_upload_entry_service.UPLOAD_STAGING_STORAGE_AREA,
            activity_ingestion_upload_entry_service.upload_staging_storage_key(staged_key),
            archive_path,
            storage,
        ):
            activity_ingestion_service.fail_ingestion_job(
                job_id,
                activity_ingestion_constants.IngestionJobErrorCode.INVALID_FILE,
                storage,
                staged_key,
                claim_token=claim_token,
            )
            return False

        # Members match and resume by their normalised name; the archive opens them by the name it stores.
        listed = {member.name: member for member in core_file_uploads.list_zip_members(archive_path)}
        members = sorted(name for name in listed if bulk_format.is_activity_member(name))
        pending = [name for name in members if state.cursor is None or name > state.cursor]

        with zipfile.ZipFile(archive_path) as archive:
            try:
                source = bulk_format.build_source(state.user_id, _member_reader(archive, listed), listed)
            except core_exceptions.DomainError as err:
                logger.warning(
                    "Bulk import archive is not a valid export",
                    extra=core_logger.context(console=True, job_id=job_id, reason=err.detail),
                )
                activity_ingestion_service.fail_ingestion_job(
                    job_id,
                    activity_ingestion_service.error_code_for(err),
                    storage,
                    staged_key,
                    claim_token=claim_token,
                )
                return False

            done, failed, cursor, handled = state.files_done, state.files_failed, state.cursor, 0
            for name in pending:
                if handled >= max_files or (deadline is not None and time.monotonic() >= deadline):
                    break
                if _import_member(archive, listed[name], state.user_id, source, job_id, storage, isolation):
                    done += 1
                else:
                    failed += 1
                cursor = name
                handled += 1
                if handled % _PROGRESS_EVERY_FILES == 0:
                    _save_progress(job_id, claim_token, cursor, done, failed)

    if handled < len(pending):
        _checkpoint(job_id, claim_token, cursor, done, failed)
        return True

    with core_database.SessionLocal() as db:
        activity_ingestion_crud.mark_bulk_completed(job_id, cursor, done, failed, db, claim_token=claim_token)
        db.commit()
    activity_ingestion_service.announce_job(
        state.user_id, job_id, activity_ingestion_constants.IngestionJobKind.BULK_IMPORT
    )
    activity_ingestion_upload_entry_service.discard_staged_upload(staged_key, storage)
    logger.info(
        "Bulk import finished",
        extra=core_logger.context(console=True, user_id=state.user_id, job_id=job_id, done=done, failed=failed),
    )
    return False


def _member_reader(
    archive: zipfile.ZipFile, members: dict[str, core_file_uploads.ZipMember]
) -> activity_ingestion_contracts.ArchiveMemberReader:
    """Build the reader a format uses to reach its manifest and sidecar files.

    Args:
        archive: The open archive.
        members: The archive's members by their normalised name.

    Returns:
        A callable returning a member's bytes, or ``None`` when it is absent.
    """

    def read(member_name: str) -> bytes | None:
        """Read one archive member.

        Args:
            member_name: The member's name in the archive.

        Returns:
            The member's bytes, or ``None`` when it is absent.

        Raises:
            PayloadTooLargeError: When the member is larger than the read limit.
        """
        try:
            info = archive.getinfo(members[member_name].stored_name)
        except KeyError:
            return None
        if info.file_size > core_file_uploads.MAX_READ_MEMBER_BYTES:
            raise core_exceptions.PayloadTooLargeError("Archive entry exceeds the allowed size")
        return archive.read(info)

    return read


def _log_bulk_failure(message: str, err: Exception, **fields: object) -> None:
    """Log why a bulk import step failed, at the level its cause calls for.

    A file the pipeline or the archive checks refuse is the user's input and is a warning without a
    traceback; a processing, storage or dependency failure, or a bug, needs an operator and is an error.

    Args:
        message: The log message.
        err: The failure.
        **fields: Context fields for the record.
    """
    if isinstance(err, core_exceptions.DomainError) and not isinstance(err, _OPERATOR_ERRORS):
        logger.warning(message, extra=core_logger.context(console=True, detail=err.detail, **fields))
        return
    logger.error(message, exc_info=err, extra=core_logger.context(console=True, **fields))


def _import_member(
    archive: zipfile.ZipFile,
    member: core_file_uploads.ZipMember,
    user_id: uuid.UUID,
    source: activity_ingestion_contracts.BulkImportSource,
    job_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> bool:
    """Import one archive member; a bad file is counted failed, an outage is raised.

    One bad file must not stop the rest, so any failure of the file itself is logged and its bytes are
    kept. A database or storage outage is not the file's fault and would fail every following file
    too, so it is raised for the batch's caller to retry from its cursor. A staged file row released
    before the file's activity referenced it is not the file's fault either: on a worker that retries it
    is raised the same way, and the retry stages the file again; without one it fails the file.

    Args:
        archive: The open archive.
        member: The member to import.
        user_id: The importing user.
        source: The source applied to the file.
        job_id: The job, for the error trail.
        storage: The blob-storage provider.
        isolation: The isolation provider the member is parsed on.

    Returns:
        True when the file was imported (or was already), False when it failed.

    Raises:
        OperationalError: When the database is unreachable.
        InterfaceError: When the database connection is unusable.
        StorageBackendUnavailableError: When the storage backend is unreachable.
        StagedFileReleasedError: When the file's staged row was released before the attach, on a worker that
            retries.
    """
    base_name = os.path.basename(member.name)
    with tempfile.TemporaryDirectory(prefix="bulk-member-") as member_dir:
        # The member's own directory keeps its base name intact, which the Strava
        # manifest and the Garmin activity id are keyed by, and means two members
        # with the same name in different folders cannot collide.
        path = os.path.join(member_dir, base_name)
        try:
            core_file_uploads.copy_zip_member(archive, member.stored_name, path)
            with core_database.SessionLocal() as db:
                activity_ingestion_pipeline_service.validate_prepare_and_store_file(
                    user_id, path, db, source=source, storage=storage, isolation=isolation
                )
        except _OUTAGE_ERRORS:
            raise
        except Exception as err:
            if (
                isinstance(err, core_exceptions.StagedFileReleasedError)
                and activity_ingestion_dispatch_service.worker_retries()
            ):
                raise
            _log_bulk_failure(
                "Bulk import: a file could not be imported", err, user_id=user_id, job_id=job_id, file=base_name
            )
            _keep_failed_member(archive, member, user_id, job_id, storage)
            return False
    return True


def _keep_failed_member(
    archive: zipfile.ZipFile,
    member: core_file_uploads.ZipMember,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
) -> None:
    """Keep a failed file's bytes where the operator can recover them.

    Args:
        archive: The open archive.
        member: The member that failed.
        user_id: The importing user.
        job_id: The job.
        storage: The blob-storage provider.
    """
    try:
        with tempfile.TemporaryDirectory(prefix="bulk-failed-") as work_dir:
            path = os.path.join(work_dir, "member")
            core_file_uploads.copy_zip_member(archive, member.stored_name, path)
            with open(path, "rb") as handle:
                storage.save_stream(
                    activity_ingestion_constants.BULK_IMPORT_ERROR_STORAGE_AREA,
                    f"{activity_ingestion_constants.bulk_import_error_prefix(user_id)}{job_id}/{os.path.basename(member.name)}",
                    handle,
                )
    except (
        core_exceptions.DomainError,
        *_UNREADABLE_MEMBER_ERRORS,
        OSError,
        ValueError,
    ) as err:
        # Best-effort: an escape here would abort the batch for one file's leftovers.
        logger.warning(
            "Bulk import: could not keep a failed file",
            exc_info=err,
            extra=core_logger.context(console=True, user_id=user_id, job_id=job_id),
        )


def _save_progress(job_id: uuid.UUID, claim_token: uuid.UUID, cursor: str | None, done: int, failed: int) -> None:
    """Record a bulk import's resume point in its own short transaction.

    Args:
        job_id: The job identifier.
        claim_token: The caller's claim on the job.
        cursor: The last member handled.
        done: Files imported so far.
        failed: Files that failed.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    with core_database.SessionLocal() as db:
        activity_ingestion_crud.record_bulk_progress(job_id, cursor, done, failed, db, claim_token=claim_token)
        db.commit()
    logger.debug("Bulk import progress saved", extra=core_logger.context(job_id=job_id, done=done, failed=failed))


def _checkpoint(job_id: uuid.UUID, claim_token: uuid.UUID, cursor: str | None, done: int, failed: int) -> None:
    """End a batch that left files over: record progress and release the job's claim.

    Releasing returns the job to ``pending`` so the next batch can claim it. Without
    durable jobs the budget is unbounded, so a batch only reaches here if it stopped
    for another reason, and the next attempt is the stale-job reaper.

    Args:
        job_id: The job identifier.
        claim_token: The caller's claim on the job.
        cursor: The last member handled.
        done: Files imported so far.
        failed: Files that failed.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    with core_database.SessionLocal() as db:
        activity_ingestion_crud.record_bulk_progress(
            job_id, cursor, done, failed, db, claim_token=claim_token, release=True
        )
        db.commit()
    logger.debug("Bulk import batch finished; files left", extra=core_logger.context(job_id=job_id))
