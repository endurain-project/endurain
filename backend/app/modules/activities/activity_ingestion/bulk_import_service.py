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
import errno
import lzma
import os
import stat
import tempfile
import threading
import time
import uuid
import zipfile
import zlib
from collections.abc import Callable, Collection, Generator, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from functools import partial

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
import core.sync_runner as core_sync_runner
import modules.activities.activity_ingestion.audit_actions as activity_ingestion_audit_actions
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.activities.activity_ingestion.crud as activity_ingestion_crud
import modules.activities.activity_ingestion.dispatch_service as activity_ingestion_dispatch_service
import modules.activities.activity_ingestion.event_publishers as activity_ingestion_event_publishers
import modules.activities.activity_ingestion.import_item_crud as activity_ingestion_import_item_crud
import modules.activities.activity_ingestion.pipeline_service as activity_ingestion_pipeline_service
import modules.activities.activity_ingestion.provider_registry as activity_ingestion_provider_registry
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.activities.activity_ingestion.service as activity_ingestion_service
import modules.activities.activity_ingestion.staging as activity_ingestion_staging
import modules.activities.activity_ingestion.upload_entry_service as activity_ingestion_upload_entry_service
import modules.server_settings.integration_service as server_settings_integration
import modules.users.users.integration_service as users_integration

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

#: What says a file itself is at fault, and the reason its owner is given; the first match counts.
_FAILURE_REASONS: tuple[
    tuple[type[Exception] | tuple[type[Exception], ...], activity_ingestion_constants.FailedFileReason], ...
] = (
    (core_exceptions.UnsupportedFormatError, activity_ingestion_constants.FailedFileReason.UNSUPPORTED_FORMAT),
    # Before its base class.
    (core_exceptions.NoActivityInFileError, activity_ingestion_constants.FailedFileReason.NO_ACTIVITIES_FOUND),
    (
        # The last four are how a damaged archive member fails to unpack.
        (
            core_exceptions.InvalidInputError,
            core_exceptions.UnsupportedMediaTypeError,
            zipfile.BadZipFile,
            zlib.error,
            lzma.LZMAError,
            EOFError,
        ),
        activity_ingestion_constants.FailedFileReason.INVALID_FILE,
    ),
)

_ARCHIVE_KEY_PREFIX = "bulk-"

# One batch: stop at whichever comes first. The time budget is a fraction of the
# job lease, so a batch can never be mistaken for a dead worker.
_BATCH_MAX_FILES = 200
_PROGRESS_EVERY_FILES = 10

# The job names its failed files up to this many (the first ones, in the order they failed), each cut to the length
# of a file name; ``files_failed`` counts them all.
_MAX_FAILED_FILES = 100
_MAX_FAILED_FILE_NAME_LENGTH = 255

# Below the import folder nothing is opened through a link, and a file is opened without waiting for a writer when it
# is a pipe. The folder itself is opened as named: the operator may have made it a link.
_FOLDER_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
_FOLDER_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_PACK_CHUNK_BYTES = 1024 * 1024

# While a folder is packed and staged, the job is touched this often. The stale-job reaper fails a
# folder import that has been quiet for longer than a few of these, so it must stay well below that.
_HEARTBEAT_SECONDS = 60.0

# The scheduled scan leaves a file alone until it has been unchanged for this long, so one that is still being copied
# into the folder is not imported half-written.
_SETTLE_SECONDS = 120.0
# A folder whose last import failed is tried again after this long although nothing in it changed, in case the cause
# was the server's. Its owner is notified of every failure, so this is also how often they hear of it.
_FAILED_SCAN_RETRY = timedelta(hours=24)


class _MemberResult(StrEnum):
    """How one archive member that did not fail ended.

    Attributes:
        IMPORTED: The file added something: an activity was stored, regrouped or recomputed from a better source.
        SKIPPED: The file was handled without error and added nothing: everything in it was already stored, the format
            filtered it out, or it held no parseable activity.
    """

    IMPORTED = "imported"
    SKIPPED = "skipped"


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


def _is_importable(member_name: str, bulk_format: activity_ingestion_contracts.BulkImportFormat) -> bool:
    """Whether a file of an archive or folder is something to import: an activity file, or a ZIP that holds them.

    Args:
        member_name: The file's ``/``-separated path.
        bulk_format: The format it is read as.

    Returns:
        True for an activity file and for a ZIP the format opens.
    """
    return bulk_format.is_activity_member(member_name) or core_file_uploads.is_opened_archive(
        member_name, bulk_format.nested_archives
    )


def _is_accepted_without_activities(
    member_names: Collection[str], bulk_format: activity_ingestion_contracts.BulkImportFormat
) -> bool:
    """Whether an archive or folder that passed the layout check has something to import besides activity files.

    Args:
        member_names: Every file of the archive or folder, ``/``-separated.
        bulk_format: The format it is read as.

    Returns:
        True when the format's manifest can list activities without a file, or a file holds health records.
    """
    if bulk_format.entries_without_files and member_names:
        return True
    return bulk_format.is_health_member is not None and any(map(bulk_format.is_health_member, member_names))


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


def scopes_beyond_activities(source: str) -> tuple[str, ...]:
    """Return the scopes a bulk import of a source needs besides ``activities:write``.

    They follow what the format writes, not what one archive holds, so a client knows them before it sends anything.

    Args:
        source: The format identifier a client selected.

    Returns:
        ``gears:write`` for a format that imports gear and ``health:write`` for one that imports health records.

    Raises:
        InvalidInputError: When no such format is registered in this process.
    """
    bulk_format = resolve_format(source)
    writes = (("gears:write", bulk_format.import_gear), ("health:write", bulk_format.import_health))
    return tuple(scope for scope, hook in writes if hook is not None)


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
    bulk_format: activity_ingestion_contracts.BulkImportFormat,
    file_count: int | None,
    db: Session,
) -> None:
    """Stage the audit row of a bulk import request in the transaction that queues the job.

    Args:
        job_id: The queued bulk-import job.
        user_id: The importing user.
        source: Where the files come from.
        bulk_format: The format the request names.
        file_count: How many importable files were found, or None when it is not known yet.
        db: The session holding the staged job row.
    """
    jasil_audit.stage(
        db,
        activity_ingestion_audit_actions.IMPORT_REQUEST,
        target_type="activity_ingestion_job",
        target_id=str(job_id),
        target_owner_id=str(user_id),
        details=activity_ingestion_audit_actions.ImportRequestDetails(
            source=source, file_count=file_count, format=activity_ingestion_audit_actions.format_name(bulk_format.name)
        ),
    )


def _refusal_of(
    err: core_exceptions.DomainError,
) -> tuple[activity_ingestion_audit_actions.ImportRefusalReason, jasil_audit.Outcome] | None:
    """Classify an error of a bulk import request as an audited refusal.

    A second import and one the account may not make are refusals by policy (``DENIED``); an archive or folder the
    import cannot accept is a request that did not succeed (``FAILURE``). Anything else (a full pool, a reused
    idempotency key) is not a refusal of the import.

    Args:
        err: What the request raised.

    Returns:
        The reason and the outcome to record, or None when the error is not an audited refusal.
    """
    reasons = activity_ingestion_audit_actions.ImportRefusalReason
    # ``_already_running`` raises the plain conflict or its subclass; other conflicts are not this refusal.
    if type(err) in (core_exceptions.ConflictError, core_exceptions.JobAlreadyRunningError):
        return reasons.ALREADY_RUNNING, jasil_audit.Outcome.DENIED
    if isinstance(err, core_exceptions.BulkImportNotAllowedError):
        return reasons.NOT_ALLOWED, jasil_audit.Outcome.DENIED
    failure = jasil_audit.Outcome.FAILURE
    if isinstance(err, core_exceptions.NoImportableFilesError):
        return reasons.NO_IMPORTABLE_FILES, failure
    if isinstance(err, core_exceptions.MissingManifestError):
        return reasons.MISSING_MANIFEST, failure
    if isinstance(err, core_exceptions.ExportInFolderError):
        return reasons.EXPORT_IN_FOLDER, failure
    if isinstance(err, core_exceptions.PayloadTooLargeError):
        return reasons.TOO_LARGE, failure
    if isinstance(err, core_exceptions.InvalidInputError | core_exceptions.UnsupportedMediaTypeError):
        return reasons.INVALID_ARCHIVE, failure
    return None


@contextlib.contextmanager
def _audited_refusals(
    user_id: uuid.UUID,
    source: activity_ingestion_audit_actions.BulkImportOrigin,
    bulk_format: activity_ingestion_contracts.BulkImportFormat,
) -> Generator[None]:
    """Record the refusal of a bulk import request, once, and let the error through.

    The request's transaction is gone or rolled back, so the row is written on its own. It holds the reason
    and the format, never a file, folder or archive name.

    Args:
        user_id: The importing user.
        source: Where the files come from.
        bulk_format: The format the request names.

    Yields:
        Nothing; the request runs inside.
    """
    try:
        yield
    except core_exceptions.DomainError as err:
        refusal = _refusal_of(err)
        if refusal is not None:
            reason, outcome = refusal
            jasil_audit.record_detached(
                activity_ingestion_audit_actions.IMPORT_REQUEST,
                outcome=outcome,
                target_owner_id=str(user_id),
                details=activity_ingestion_audit_actions.ImportRequestDetails(
                    source=source,
                    file_count=None,
                    format=activity_ingestion_audit_actions.format_name(bulk_format.name),
                    reason=reason,
                ),
            )
        raise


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
    member is read, so the files of a ZIP inside it are not counted yet. The import itself runs on a worker.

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
        InvalidInputError: For an unknown source, a non-ZIP name, an archive the format's layout check refuses
            or an archive with nothing importable (no activity file, unless the format takes entries from its
            manifest).
        BulkImportNotAllowedError: When the account may not import in bulk, unless the key names an import accepted
            before.
        IdempotencyKeyReusedError: When the key was already used for a different archive.
        ConflictError: When the user already has an import running.
        DomainError: When the shared upload validators or the archive caps reject it.
        PoolFullError: On the local profile, when the in-process pool is full.
    """
    activity_ingestion_dispatch_service.require_capacity()
    bulk_format = resolve_format(source)
    with _audited_refusals(user_id, activity_ingestion_audit_actions.BulkImportOrigin.ARCHIVE, bulk_format):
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
        if prior is None:
            users_integration.require_bulk_import_allowed(user_id, db)
            if running_id is not None:
                raise _already_running(running_id)
        # The check read, which holds a pooled connection until the transaction ends; the archive can be
        # 500 MiB, so staging it must not keep that connection.
        db.commit()

        incoming_path = save_upload(
            kind=core_file_uploads.UploadKind.BULK_ARCHIVE,
            upload_dir=core_config.FILES_UPLOAD_INCOMING_DIR,
            filename=f"{uuid.uuid4().hex}.zip",
            nested_archive_patterns=bulk_format.nested_archives,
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
            members = core_file_uploads.list_zip_members(
                incoming_path, nested_archive_patterns=bulk_format.nested_archives
            )
            names = [member.name for member in members]
            if bulk_format.check_layout is not None:
                bulk_format.check_layout(names)
            importable = [name for name in names if _is_importable(name, bulk_format)]
            # How many files the ZIPs inside the archive hold is known once a worker opens them.
            files_total = len(importable) if all(map(bulk_format.is_activity_member, importable)) else None
            if not importable and not _is_accepted_without_activities(names, bulk_format):
                raise core_exceptions.NoImportableFilesError("The archive contains no importable files")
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
                job_id, user_id, activity_ingestion_audit_actions.BulkImportOrigin.ARCHIVE, bulk_format, files_total, db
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

    The request only checks the folder's layout and that it holds something importable, and records the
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
        InvalidInputError: For an unknown source, a folder the format's layout check refuses or an empty folder.
        BulkImportNotAllowedError: When the account may not import in bulk.
        ConflictError: When the user already has an import running.
        PoolFullError: When the in-process pool is full.
    """
    activity_ingestion_dispatch_service.require_node_capacity()
    bulk_format = resolve_format(source)
    with _audited_refusals(user_id, activity_ingestion_audit_actions.BulkImportOrigin.SERVER_DIRECTORY, bulk_format):
        users_integration.require_bulk_import_allowed(user_id, db)
        _ensure_none_running(user_id, db)
        directory = bulk_format.drop_directory(user_id)
        os.makedirs(directory, exist_ok=True)
        names = _folder_file_names(directory)
        if bulk_format.check_layout is not None and names:
            bulk_format.check_layout(names)
        if not any(_is_importable(name, bulk_format) for name in names) and not _is_accepted_without_activities(
            names, bulk_format
        ):
            raise core_exceptions.NoImportableFilesError("There is nothing to import in your import folder")

        job_id = _queue_directory_import(
            user_id,
            activity_ingestion_audit_actions.BulkImportOrigin.SERVER_DIRECTORY,
            bulk_format,
            directory,
            storage,
            isolation,
            db,
        )
        return _job_view(job_id, user_id, db)


def _queue_directory_import(
    user_id: uuid.UUID,
    origin: activity_ingestion_audit_actions.BulkImportOrigin,
    bulk_format: activity_ingestion_contracts.BulkImportFormat,
    directory: str,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    db: Session,
    *,
    settled_before: float | None = None,
) -> uuid.UUID:
    """Record the import of a folder and start packing it on this node.

    Args:
        user_id: The importing user.
        origin: Who asked for the import, for the audit trail.
        bulk_format: The format the folder holds.
        directory: The folder.
        storage: The blob-storage provider.
        isolation: The isolation provider the folder's files are parsed on.
        db: Database session.
        settled_before: Leave out the files changed after this Unix time; ``None`` takes every file.

    Returns:
        The queued job's id.

    Raises:
        ConflictError: When the user already has an import running.
        PoolFullError: When the in-process pool is full.
    """
    job_id = uuid.uuid4()
    try:
        activity_ingestion_crud.create_ingestion_job(
            job_id,
            user_id,
            activity_ingestion_constants.IngestionJobKind.BULK_IMPORT,
            db,
            import_source=bulk_format.name,
        )
        _stage_import_request(job_id, user_id, origin, bulk_format, None, db)
        db.commit()
    except IntegrityError as err:
        db.rollback()
        raise _already_running(activity_ingestion_crud.get_active_bulk_import_job_id(user_id, db)) from err

    try:
        activity_ingestion_dispatch_service.run_on_this_node(
            feed_archive_from_directory,
            job_id,
            user_id,
            bulk_format.name,
            directory,
            storage,
            isolation,
            settled_before=settled_before,
        )
    except core_local_pool.PoolFullError:
        activity_ingestion_service.fail_ingestion_job(
            job_id, activity_ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED, storage
        )
        raise
    logger.info(
        "Bulk import from the import folder accepted",
        extra=core_logger.context(console=True, user_id=user_id, job_id=job_id, origin=origin.value),
    )
    return job_id


def scan_import_folders(
    clock: platform_providers.ClockProvider,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> int:
    """Queue an import of every active user's plain-file import folder that holds something new, when switched on.

    Only this node's folders are seen, and they are packed on its in-process pool. A folder with nothing ready is
    passed over without a job or an audit row. When the pool is full the rest wait for the next scan.

    Args:
        clock: The platform clock provider.
        storage: The blob-storage provider the archives are staged in.
        isolation: The isolation provider the files are parsed on.

    Returns:
        The number of imports queued.
    """
    with core_database.SessionLocal() as db:
        if not server_settings_integration.is_bulk_import_folder_scan_enabled(db):
            logger.debug("Skipped the import folder scan, which is switched off")
            return 0

    now = clock.now()
    queued = 0
    for user_id in _import_folder_owners():
        try:
            activity_ingestion_dispatch_service.require_node_capacity()
            queued += _import_folder_if_ready(user_id, now, storage, isolation)
        except core_local_pool.PoolFullError:
            logger.warning(
                "Stopped the import folder scan: the import pool is full", extra=core_logger.context(queued=queued)
            )
            break
        except core_exceptions.ConflictError:
            logger.debug("Skipped an import folder: an import just started", extra=core_logger.context(user_id=user_id))
    logger.debug("Scanned the import folders", extra=core_logger.context(queued=queued))
    return queued


def _import_folder_owners() -> list[uuid.UUID]:
    """List whose import folders exist on this node.

    Returns:
        The ids the folders are named after, in order; a folder named anything else belongs to no user.
    """
    owners: list[uuid.UUID] = []
    with os.scandir(core_config.FILES_BULK_IMPORT_DIR) as entries:
        for entry in entries:
            with contextlib.suppress(ValueError):
                user_id = uuid.UUID(entry.name)
                if str(user_id) == entry.name and entry.is_dir():
                    owners.append(user_id)
    return sorted(owners)


def _import_folder_if_ready(
    user_id: uuid.UUID,
    now: datetime,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> bool:
    """Queue the import of one user's folder unless there is nothing to do.

    Args:
        user_id: The folder's owner.
        now: The time of the scan.
        storage: The blob-storage provider.
        isolation: The isolation provider the files are parsed on.

    Returns:
        Whether an import was queued.

    Raises:
        ConflictError: When another import of the user started meanwhile.
        PoolFullError: When the in-process pool filled meanwhile.
    """
    bulk_format = _generic_format()
    directory = bulk_format.drop_directory(user_id)
    settled_before = now.timestamp() - _SETTLE_SECONDS
    changed_at = _ready_folder_change(directory, bulk_format, settled_before)
    if changed_at is None:
        return False
    with core_database.SessionLocal() as db:
        user = users_integration.get_user(user_id, db)
        if user is None or not user.active:
            logger.debug("Skipped the import folder of no active user", extra=core_logger.context(user_id=user_id))
            return False
        if not users_integration.get_account_limits(user_id, db).bulk_import_allowed:
            logger.debug(
                "Skipped an import folder: its account may not import in bulk",
                extra=core_logger.context(user_id=user_id),
            )
            return False
        if activity_ingestion_crud.get_active_bulk_import_job_id(user_id, db) is not None:
            logger.debug("Skipped an import folder: an import is running", extra=core_logger.context(user_id=user_id))
            return False
        last = activity_ingestion_crud.get_last_folder_import(user_id, bulk_format.name, db)
        if last is not None and not _is_worth_another_import(last, changed_at, now):
            logger.debug(
                "Skipped an import folder: nothing changed since its last import",
                extra=core_logger.context(user_id=user_id),
            )
            return False
        _queue_directory_import(
            user_id,
            activity_ingestion_audit_actions.BulkImportOrigin.SCHEDULED_SCAN,
            bulk_format,
            directory,
            storage,
            isolation,
            db,
            settled_before=settled_before,
        )
    return True


def _is_worth_another_import(
    last: activity_ingestion_contracts.LastFolderImport, changed_at: float, now: datetime
) -> bool:
    """Decide whether a folder that still holds files after an import is imported again.

    An import leaves its files behind when it could not pack them, or could not remove them (a read-only folder), so
    trying again on every scan would repeat the same end and its notification.

    Args:
        last: The folder's last import.
        changed_at: When anything in the folder last changed, as a Unix time.
        now: The time of the scan.

    Returns:
        True when the folder changed since the last import read it (a file that was still too new for that import
        counts as a change), or when that import failed long enough ago.
    """
    if changed_at > last.created_at.timestamp() - _SETTLE_SECONDS:
        return True
    return last.failed and now - last.created_at >= _FAILED_SCAN_RETRY


def _ready_folder_change(
    directory: str, bulk_format: activity_ingestion_contracts.BulkImportFormat, settled_before: float
) -> float | None:
    """Return when a folder last changed, if it holds a file that can be imported now.

    Args:
        directory: The import folder.
        bulk_format: The format deciding which files are imported.
        settled_before: The Unix time after which a changed file is too new to import.

    Returns:
        The latest change of any file or directory in it, as a Unix time, or ``None`` when no file is ready.
    """
    try:
        folder = os.stat(directory)
    except OSError:
        return None
    changed_at, ready = folder.st_ctime, False
    for root, dirs, files in os.walk(directory, followlinks=False):
        for name in (*dirs, *files):
            path = os.path.join(root, name)
            try:
                found = os.lstat(path)
            except OSError:
                # It went away while the folder was read.
                continue
            changed_at = max(changed_at, found.st_ctime)
            ready = ready or (
                _is_packable(found, folder.st_dev)
                and _is_settled(found, settled_before)
                and _is_importable(os.path.relpath(path, directory).replace(os.sep, "/"), bulk_format)
            )
    return changed_at if ready else None


def _folder_file_names(directory: str) -> list[str]:
    """List the files of a folder, as the names they would have as archive members.

    Args:
        directory: The user's import folder.

    Returns:
        The path of every file below the folder, relative to it and ``/``-separated.
    """
    return [
        os.path.relpath(os.path.join(root, name), directory).replace(os.sep, "/")
        for root, _dirs, files in os.walk(directory, followlinks=False)
        for name in files
    ]


def feed_archive_from_directory(
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    source: str,
    directory: str,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    *,
    settled_before: float | None = None,
) -> None:
    """Pack a user's import folder into the job's archive, stage it, and start it.

    The activity files are removed only once the job that owns the staged archive is
    committed, so a failure leaves the user's files where they put them; the manifest and the media of a provider
    export stay for the next import of the folder. The folder
    is checked to be an export of its format before it is staged, so a folder the
    format refuses fails the job with the format's reason and keeps the files too.

    Args:
        job_id: The bulk-import job to attach the archive to.
        user_id: The importing user.
        source: The archive format the folder holds.
        directory: The folder to pack.
        storage: The blob-storage provider.
        isolation: The isolation provider the folder's files are parsed on.
        settled_before: Leave out the files changed after this Unix time; ``None`` takes every file.
    """
    packed: list[_PackedFile] = []
    try:
        with core_database.SessionLocal() as db:
            is_open = activity_ingestion_crud.mark_packing(job_id, db)
            db.commit()
        if not is_open:
            logger.warning(
                "Bulk import was closed before its folder was packed; the files were left in place",
                extra=core_logger.context(user_id=user_id, job_id=job_id),
            )
            return
        with _heartbeat(job_id):
            bulk_format = resolve_format(source)
            key = _archive_key(job_id)
            with tempfile.TemporaryDirectory(prefix="bulk-import-pack-") as work_dir:
                archive_path = os.path.join(work_dir, "import.zip")
                _pack_directory(directory, archive_path, bulk_format, packed, settled_before=settled_before)
                # Raises when the folder is not an export of its format, while the user's files are still theirs.
                with core_file_uploads.open_zip_archive(
                    archive_path, work_dir, nested_archive_patterns=bulk_format.nested_archives
                ) as archive:
                    bulk_format.build_source(user_id, _member_reader(archive), archive.members)
                    files_total = sum(map(bulk_format.is_activity_member, archive.members))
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

    # Only now does the staged archive own the files, so consuming them is safe. The manifest and the media stay:
    # a later import of the same folder, with more activity files, reads them again.
    _consume_packed_files(directory, [entry for entry in packed if _is_importable(entry.member, bulk_format)], user_id)

    if not activity_ingestion_dispatch_service.worker_retries():
        run_bulk_import_job(job_id, storage, isolation)


@dataclass(frozen=True)
class _PackedFile:
    """One file of an import folder that was written into the archive.

    Attributes:
        member: Its archive name: its path below the folder, ``/``-separated. A file or directory name never holds
            a ``/``, so the name splits back into that path.
        device: ``st_dev`` of the file that was packed.
        inode: ``st_ino`` of the file that was packed.
        size: Its size when it was opened to be packed.
        modified_ns: Its modification time then, in nanoseconds.
    """

    member: str
    device: int
    inode: int
    size: int
    modified_ns: int

    def is_still(self, found: os.stat_result) -> bool:
        """Whether a file is the packed one with the content that was packed.

        Args:
            found: The status of the file the name points at now.

        Returns:
            False when it is another file, or was written to since it was opened to be packed.
        """
        return (found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns) == (
            self.device,
            self.inode,
            self.size,
            self.modified_ns,
        )


def _is_packable(found: os.stat_result, device: int) -> bool:
    """Whether a file of the import folder is a plain file that is only there.

    Args:
        found: The file's own status, not that of what a link points at.
        device: The folder's device.

    Returns:
        False for a link, a file that is not a regular file, one with a second hard link, or one on another device.
    """
    return stat.S_ISREG(found.st_mode) and found.st_nlink == 1 and found.st_dev == device


def _is_settled(found: os.stat_result, settled_before: float) -> bool:
    """Whether a file has not changed since a time.

    The change time is used, not the modification time: a copy that keeps the original's modification time makes a file
    look old while it is written, and every write or rename moves the change time.

    Args:
        found: The file's status.
        settled_before: The time, as a Unix time.

    Returns:
        True when the last change is not after it.
    """
    return found.st_ctime <= settled_before


def _pack_directory(
    directory: str,
    archive_path: str,
    bulk_format: activity_ingestion_contracts.BulkImportFormat,
    packed: list[_PackedFile],
    *,
    settled_before: float | None = None,
) -> None:
    """Zip the export's files in a folder, refusing links and anything outside it.

    Another process may change the folder while it is packed, so no file is reached by its path twice: the walk
    holds each directory open and does not follow a link below the folder, each file is opened once relative to
    its directory without following a link, checked on that descriptor and copied from it. A file that is not a
    regular file, has a second hard link (so it is also somewhere else) or is on another device than the folder (a
    mount inside it) is left out.

    Args:
        directory: The folder to pack.
        archive_path: Where to write the archive.
        bulk_format: The format deciding which files belong to the export.
        packed: Receives every file written, with the identity it had when it was read.
        settled_before: Leave out the files changed after this Unix time; ``None`` takes every file.

    Raises:
        PayloadTooLargeError: When the folder exceeds the archive caps.
    """
    total_bytes = 0
    root_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        root_device = os.fstat(root_fd).st_dev
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for dirpath, _dirs, files, dir_fd in os.fwalk(".", dir_fd=root_fd, follow_symlinks=False):
                parents = dirpath.split(os.sep)[1:]
                for name in sorted(files):
                    member = "/".join((*parents, name))
                    if not bulk_format.is_export_member(member):
                        continue
                    file_fd = _open_packable_file(name, dir_fd, root_device)
                    if file_fd is None:
                        continue
                    try:
                        found = os.fstat(file_fd)
                        if settled_before is not None and not _is_settled(found, settled_before):
                            continue
                        total_bytes += found.st_size
                        if total_bytes > core_file_uploads.MAX_ARCHIVE_UNCOMPRESSED_BYTES or len(packed) >= (
                            core_file_uploads.MAX_ARCHIVE_MEMBERS
                        ):
                            raise core_exceptions.PayloadTooLargeError("The import folder is too large for one import")
                        _write_member(archive, member, file_fd, found)
                    finally:
                        os.close(file_fd)
                    packed.append(
                        _PackedFile(
                            member=member,
                            device=found.st_dev,
                            inode=found.st_ino,
                            size=found.st_size,
                            modified_ns=found.st_mtime_ns,
                        )
                    )
    finally:
        os.close(root_fd)


def _open_packable_file(name: str, dir_fd: int, device: int) -> int | None:
    """Open a file of the import folder if it may be packed.

    Args:
        name: The file's name in its directory.
        dir_fd: The descriptor of that directory.
        device: The folder's device.

    Returns:
        The open descriptor, or None for a link, a file that is not a regular file, one with a second hard link,
        or one on another device.
    """
    try:
        # A socket or a device cannot be opened as a file, or must not be, so what is not a regular file is left out
        # before any open.
        listed = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        if stat.S_ISREG(listed.st_mode):
            file_fd = os.open(name, _FOLDER_FILE_FLAGS, dir_fd=dir_fd)
            found = os.fstat(file_fd)
            if (found.st_dev, found.st_ino) == (listed.st_dev, listed.st_ino) and _is_packable(found, device):
                return file_fd
            os.close(file_fd)
    except OSError as err:
        if err.errno != errno.ELOOP:
            raise
    logger.warning(
        "Bulk import: a file in the import folder is a link, a hard link, not a regular file or on another device; "
        "it was not imported",
        extra=core_logger.context(console=True, file=name),
    )
    return None


def _zip_date(mtime: float) -> tuple[int, int, int, int, int, int]:
    """Give a modification time as the date a zip entry stores, the nearest one when it is outside the range.

    A zip stores the years 1980 to 2107, as ``ZipFile(strict_timestamps=False)`` does.

    Args:
        mtime: The file's modification time.

    Returns:
        The year, month, day, hour, minute and second.
    """
    year, month, day, hour, minute, second = time.localtime(mtime)[:6]
    if year < 1980:
        return (1980, 1, 1, 0, 0, 0)
    if year > 2107:
        return (2107, 12, 31, 23, 59, 59)
    return (year, month, day, hour, minute, second)


def _write_member(archive: zipfile.ZipFile, member: str, file_fd: int, found: os.stat_result) -> None:
    """Copy an open file into the archive, as ``ZipFile.write`` would store it.

    At most the size the file had when it was checked is copied, so a file that grows meanwhile cannot pass the
    archive caps.

    Args:
        archive: The archive being written.
        member: The member's name.
        file_fd: The open file.
        found: The file's status when it was opened.
    """
    entry = zipfile.ZipInfo(member, _zip_date(found.st_mtime))
    entry.external_attr = (found.st_mode & 0xFFFF) << 16
    entry.file_size = found.st_size
    entry.compress_type = archive.compression
    remaining = found.st_size
    with archive.open(entry, "w") as target:
        while remaining and (chunk := os.read(file_fd, min(_PACK_CHUNK_BYTES, remaining))):
            target.write(chunk)
            remaining -= len(chunk)


def _consume_packed_files(directory: str, packed: list[_PackedFile], user_id: uuid.UUID) -> None:
    """Remove the files of an import folder that its staged archive now holds.

    A file that cannot be removed, or that another process replaced or wrote to since it was packed, is left in place
    with a warning: its archived copy may be incomplete, as of a file that was still being copied into the folder.

    Args:
        directory: The import folder.
        packed: The files that were packed.
        user_id: The importing user.
    """
    for entry in packed:
        name = entry.member.rsplit("/", 1)[-1]
        try:
            removed = _remove_packed_file(directory, entry)
        except OSError as err:
            logger.warning(
                "Bulk import: staged a file but could not remove the original",
                exc_info=err,
                extra=core_logger.context(console=True, user_id=user_id, file=name),
            )
            continue
        if not removed:
            logger.warning(
                "Bulk import: a staged file was changed or replaced before it could be removed; it was left in place",
                extra=core_logger.context(console=True, user_id=user_id, file=name),
            )


def _remove_packed_file(directory: str, entry: _PackedFile) -> bool:
    """Unlink one packed file, only if its name still points at the file that was packed, unchanged.

    The path is followed one directory at a time without following a link, and the name is unlinked relative to
    the directory that was opened, so a directory swapped for a link never leads outside the folder.

    Args:
        directory: The import folder.
        entry: The file that was packed.

    Returns:
        Whether it was removed; False when the name now points at another file or the file was written to.

    Raises:
        OSError: When a directory on its path is now a link or gone, or the file cannot be removed.
    """
    *parents, name = entry.member.split("/")
    dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for parent in parents:
            child_fd = os.open(parent, _FOLDER_DIRECTORY_FLAGS, dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = child_fd
        found = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        if not entry.is_still(found):
            return False
        os.unlink(name, dir_fd=dir_fd)
    finally:
        os.close(dir_fd)
    return True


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


def _batch_max_files() -> int:
    """Return the most files one batch imports for the active profile.

    Returns:
        The file budget; unbounded when nothing re-queues a batch, so it has to run to the end.
    """
    if not activity_ingestion_dispatch_service.worker_retries():
        return 10**9
    return _BATCH_MAX_FILES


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

    def fail(code: activity_ingestion_constants.IngestionJobErrorCode) -> None:
        """Fail the job for good and discard its archive.

        Args:
            code: Why the import cannot go on.
        """
        activity_ingestion_service.fail_ingestion_job(job_id, code, storage, staged_key, claim_token=claim_token)

    try:
        bulk_format = resolve_format(state.import_source)
    except core_exceptions.InvalidInputError:
        fail(activity_ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED)
        return False

    max_files = _batch_max_files()
    deadline = core_sync_runner.pass_deadline() if activity_ingestion_dispatch_service.worker_retries() else None

    with tempfile.TemporaryDirectory(prefix="bulk-import-") as work_dir:
        archive_path = os.path.join(work_dir, "archive.zip")
        if not activity_ingestion_staging.copy_blob_to_path(
            activity_ingestion_upload_entry_service.UPLOAD_STAGING_STORAGE_AREA,
            activity_ingestion_upload_entry_service.upload_staging_storage_key(staged_key),
            archive_path,
            storage,
        ):
            fail(activity_ingestion_constants.IngestionJobErrorCode.INVALID_FILE)
            return False

        with contextlib.ExitStack() as opened:
            try:
                archive = opened.enter_context(
                    core_file_uploads.open_zip_archive(
                        archive_path, work_dir, nested_archive_patterns=bulk_format.nested_archives
                    )
                )
            except core_exceptions.DomainError as err:
                _log_bulk_failure("Bulk import: the archive cannot be read", err, job_id=job_id)
                fail(activity_ingestion_service.error_code_for(err))
                return False

            members = sorted(filter(bulk_format.is_activity_member, archive.members))
            # The first batch looks at every file, as the total leaves out those without an activity; a later one only
            # at the files it can still import.
            first_look = state.files_left_out is None
            left_out = _without_activity(archive, members if first_look else _pending(members, [], state.cursor))
            if (
                first_look
                and len(left_out) == len(members)
                and not _is_accepted_without_activities(archive.members, bulk_format)
            ):
                fail(activity_ingestion_constants.IngestionJobErrorCode.NO_ACTIVITIES_FOUND)
                return False
            members = [name for name in members if name not in left_out]

            if (
                bulk_format.import_gear is not None
                and state.gear_created is None
                and not _import_gear(
                    job_id,
                    state.user_id,
                    bulk_format.import_gear,
                    _member_reader(archive),
                    archive.members,
                    staged_key,
                    claim_token,
                    storage,
                )
            ):
                return False
            try:
                source = replace(
                    bulk_format.build_source(state.user_id, _member_reader(archive), archive.members), job_id=job_id
                )
            except core_exceptions.DomainError as err:
                logger.warning(
                    "Bulk import archive is not a valid export",
                    extra=core_logger.context(console=True, job_id=job_id, reason=err.detail),
                )
                fail(activity_ingestion_service.error_code_for(err))
                return False

            # The files come first, then the manifest's entries without a file; the cursor names the last one handled.
            entries = source.fileless_entries()
            entry_ids = set(entries)
            pending = _pending(members, entries, state.cursor)
            files_total = state.files_total
            if first_look:
                # The accepted total counts files by their name; what they hold and the manifest are read here.
                files_total = len(members) + len(entries)
                _save_total(job_id, claim_token, files_total, len(left_out))

            done, failed, skipped = state.files_done, state.files_failed, state.files_skipped
            unmatched = state.rows_unmatched
            failed_files = list(state.failed_files)
            cursor, handled = state.cursor, 0
            for name in pending:
                # Opening a large archive can take the whole time budget, so a batch always imports one file.
                if handled >= max_files or (handled and deadline is not None and time.monotonic() >= deadline):
                    break
                if name not in entry_ids:
                    result, member_unmatched = _import_member(
                        archive, archive.members[name], state.user_id, source, job_id, storage, isolation
                    )
                    failed_name = _failed_name(archive.members[name])
                else:
                    result, member_unmatched = _import_entry(name, state.user_id, source, job_id), 0
                    failed_name = name
                if isinstance(result, activity_ingestion_constants.FailedFileReason):
                    failed += 1
                    if len(failed_files) < _MAX_FAILED_FILES:
                        failed_files.append(
                            activity_ingestion_contracts.FailedFile(failed_name[:_MAX_FAILED_FILE_NAME_LENGTH], result)
                        )
                else:
                    done += 1
                    skipped += result is _MemberResult.SKIPPED
                    unmatched += member_unmatched
                cursor = name
                handled += 1
                if handled % _PROGRESS_EVERY_FILES == 0:
                    _save_progress(job_id, claim_token, cursor, done, failed, skipped, unmatched, failed_files)

            if handled == len(pending) and bulk_format.import_health is not None and not state.health_imported:
                # Saved first, so a run that dies in the health step does not import the last files again.
                _save_progress(job_id, claim_token, cursor, done, failed, skipped, unmatched, failed_files)
                _import_health(
                    job_id,
                    state.user_id,
                    bulk_format.import_health,
                    _member_reader(archive),
                    archive.members,
                    claim_token,
                )

    if handled < len(pending):
        _checkpoint(job_id, claim_token, cursor, done, failed, skipped, unmatched, failed_files)
        return True

    with core_database.SessionLocal() as db:
        activity_ingestion_crud.mark_bulk_completed(
            job_id, cursor, done, failed, skipped, unmatched, failed_files, db, claim_token=claim_token
        )
        source.finish(db)
        activity_ingestion_service.stage_bulk_import_end(
            job_id,
            state.user_id,
            state.import_source,
            None,
            db,
            files_total=files_total,
            files_done=done,
            files_skipped=skipped,
            files_failed=failed,
        )
        db.commit()
    activity_ingestion_service.announce_job(
        state.user_id, job_id, activity_ingestion_constants.IngestionJobKind.BULK_IMPORT
    )
    activity_ingestion_upload_entry_service.discard_staged_upload(staged_key, storage)
    logger.info(
        "Bulk import finished",
        extra=core_logger.context(
            console=True, user_id=state.user_id, job_id=job_id, done=done, skipped=skipped, failed=failed
        ),
    )
    return False


def _import_gear(
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    import_gear: Callable[
        [uuid.UUID, activity_ingestion_contracts.ArchiveMemberReader, Collection[str], Session],
        activity_ingestion_contracts.ImportedGear,
    ],
    read_member: activity_ingestion_contracts.ArchiveMemberReader,
    member_names: Collection[str],
    staged_key: str,
    claim_token: uuid.UUID,
    storage: platform_providers.StorageProvider,
) -> bool:
    """Import the export's gear and record on the job what that did, in one transaction.

    A gear file that cannot be read fails the job, with nothing of the gear stored.

    Args:
        job_id: The job identifier.
        user_id: The importing user.
        import_gear: The format's gear import.
        read_member: Reads a member of the archive by name.
        member_names: The archive's member names.
        staged_key: The storage key of the job's archive.
        claim_token: The caller's claim on the job.
        storage: The blob-storage provider.

    Returns:
        True when the gear was imported; False when the job was failed.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    try:
        with core_database.SessionLocal() as db:
            imported = import_gear(user_id, read_member, member_names, db)
            activity_ingestion_crud.record_bulk_gear(job_id, imported, db, claim_token=claim_token)
            activity_ingestion_import_item_crud.record_gear(job_id, imported.gear_ids, imported.component_ids, db)
            db.commit()
    except core_exceptions.JobClaimLostError:
        raise
    except core_exceptions.DomainError:
        logger.warning(
            "Bulk import: a gear file of the export cannot be read",
            extra=core_logger.context(console=True, user_id=user_id, job_id=job_id),
        )
        activity_ingestion_service.fail_ingestion_job(
            job_id,
            activity_ingestion_constants.IngestionJobErrorCode.INVALID_GEAR_FILE,
            storage,
            staged_key,
            claim_token=claim_token,
        )
        return False
    logger.info(
        "Bulk import gear imported",
        extra=core_logger.context(
            console=True,
            user_id=user_id,
            job_id=job_id,
            gear=len(imported.gear_ids),
            components=len(imported.component_ids),
        ),
    )
    return True


def _import_health(
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    import_health: Callable[
        [uuid.UUID, activity_ingestion_contracts.ArchiveMemberReader, Collection[str], Session],
        Sequence[activity_ingestion_contracts.ImportedHealth],
    ],
    read_member: activity_ingestion_contracts.ArchiveMemberReader,
    member_names: Collection[str],
    claim_token: uuid.UUID,
) -> None:
    """Import the export's health records and record on the job what that did, in one transaction.

    Args:
        job_id: The job identifier.
        user_id: The importing user.
        import_health: The format's import of health records.
        read_member: Reads a member of the archive by name.
        member_names: The archive's member names.
        claim_token: The caller's claim on the job.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    with core_database.SessionLocal() as db:
        imported = import_health(user_id, read_member, member_names, db)
        activity_ingestion_crud.record_bulk_health(job_id, imported, db, claim_token=claim_token)
        activity_ingestion_import_item_crud.record_health(job_id, imported, db)
        db.commit()
    logger.info(
        "Bulk import health records imported",
        extra=core_logger.context(
            {f"{health.kind.value}_created": len(health.created) for health in imported},
            console=True,
            user_id=user_id,
            job_id=job_id,
        ),
    )


def _pending(members: list[str], entries: list[str], cursor: str | None) -> list[str]:
    """List what a batch still has to import: the archive's files, then the manifest's entries without a file.

    The cursor is the last name handled. A cursor that is one of the entries means every file was handled, so the
    entries after it are what is left, whatever the entries' ids sort like next to the files' names; any other cursor
    is a file's, and the entries all follow the files after it.

    Args:
        members: The names of the archive's activity files, sorted.
        entries: The ids of the manifest's entries without a file, sorted.
        cursor: The last name handled, or ``None`` at the start.

    Returns:
        The names left, in the order they are imported.
    """
    if cursor is not None and cursor in entries:
        return [entry for entry in entries if entry > cursor]
    return [name for name in members if cursor is None or name > cursor] + entries


def _without_activity(archive: core_file_uploads.ZipArchive, names: list[str]) -> set[str]:
    """Find the files that hold no activity: the FIT files a watch writes of its monitoring, sleep and the like.

    Only the first bytes of each are read. A file that cannot be read stays in, so its import reports it.

    Args:
        archive: The open archive.
        names: The names to look at.

    Returns:
        The names of the files that are known to hold something else than an activity.
    """
    found = set()
    for name in names:
        try:
            if activity_ingestion_pipeline_service.is_without_activity(name, partial(archive.read_head, name)):
                found.add(name)
        except core_file_uploads.UNREADABLE_MEMBER_ERRORS:
            continue
    return found


def _save_total(job_id: uuid.UUID, claim_token: uuid.UUID, files_total: int, files_left_out: int) -> None:
    """Record the number of files and entries a bulk import has and leaves out, in its own short transaction.

    Args:
        job_id: The job identifier.
        claim_token: The caller's claim on the job.
        files_total: Files and entries without a file the import imports.
        files_left_out: Files that hold no activity.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    with core_database.SessionLocal() as db:
        activity_ingestion_crud.record_bulk_total(job_id, files_total, files_left_out, db, claim_token=claim_token)
        db.commit()
    logger.debug(
        "Bulk import total saved",
        extra=core_logger.context(job_id=job_id, total=files_total, left_out=files_left_out),
    )


def _member_reader(archive: core_file_uploads.ZipArchive) -> activity_ingestion_contracts.ArchiveMemberReader:
    """Build the reader a format uses to reach its manifest and sidecar files.

    Args:
        archive: The open archive.

    Returns:
        A callable returning a member's bytes, or ``None`` when it is absent.
    """

    def read(member_name: str, max_bytes: int) -> bytes | None:
        """Read one archive member.

        Args:
            member_name: The member's name in the archive.
            max_bytes: The most the caller accepts; :data:`core_file_uploads.MAX_READ_MEMBER_BYTES` is the ceiling.

        Returns:
            The member's bytes, or ``None`` when it is absent.

        Raises:
            PayloadTooLargeError: When the member is larger than the limit, by its header or once inflated.
        """
        member = archive.members.get(member_name)
        if member is None:
            return None
        limit = min(max_bytes, core_file_uploads.MAX_READ_MEMBER_BYTES)
        if member.size > limit:
            raise core_exceptions.PayloadTooLargeError("Archive entry exceeds the allowed size")
        return archive.read(member_name, max_bytes=limit)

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


def _failure_reason(err: Exception) -> activity_ingestion_constants.FailedFileReason:
    """Map what one file failed with to the reason its owner is given.

    Args:
        err: The failure.

    Returns:
        The reason; ``PROCESSING_FAILED`` for a failure that does not say the file is at fault.
    """
    for error_types, reason in _FAILURE_REASONS:
        if isinstance(err, error_types):
            return reason
    return activity_ingestion_constants.FailedFileReason.PROCESSING_FAILED


def _import_member(
    archive: core_file_uploads.ZipArchive,
    member: core_file_uploads.ZipMember,
    user_id: uuid.UUID,
    source: activity_ingestion_contracts.BulkImportSource,
    job_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> tuple[_MemberResult | activity_ingestion_constants.FailedFileReason, int]:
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
        ``IMPORTED`` when the file added something, ``SKIPPED`` when it was handled and added nothing, why it
        failed when it could not be imported, and how many manifest rows of the file's group could not be placed on a
        leg.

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
            archive.copy(member.name, path)
            with core_database.SessionLocal() as db:
                stored = activity_ingestion_pipeline_service.validate_prepare_and_store_file(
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
            return _failure_reason(err), 0
    if stored is None:
        return _MemberResult.SKIPPED, 0
    return (_MemberResult.IMPORTED if stored.added else _MemberResult.SKIPPED), stored.unmatched_rows


def _import_entry(
    entry_id: str, user_id: uuid.UUID, source: activity_ingestion_contracts.BulkImportSource, job_id: uuid.UUID
) -> _MemberResult | activity_ingestion_constants.FailedFileReason:
    """Import one of the manifest's entries without a file; a bad entry is counted failed, an outage is raised.

    There are no bytes to keep, so a failed entry is only named, by its id, and logged with ids alone.

    Args:
        entry_id: The id of the entry.
        user_id: The importing user.
        source: The source that lists the entry.
        job_id: The job, for the error trail.

    Returns:
        ``IMPORTED`` when the entry was stored, ``SKIPPED`` when the owner had it already, why it failed when it
        could not be imported.

    Raises:
        OperationalError: When the database is unreachable.
        InterfaceError: When the database connection is unusable.
        StorageBackendUnavailableError: When the storage backend is unreachable.
    """
    try:
        with core_database.SessionLocal() as db:
            stored = activity_ingestion_pipeline_service.store_fileless_entry(user_id, entry_id, db, source=source)
    except _OUTAGE_ERRORS:
        raise
    except (core_exceptions.DomainError, SQLAlchemyError) as err:
        _log_bulk_failure(
            "Bulk import: an activity without a file could not be imported",
            err,
            user_id=user_id,
            job_id=job_id,
            entry=entry_id,
        )
        return _failure_reason(err)
    return _MemberResult.IMPORTED if stored.added else _MemberResult.SKIPPED


def _failed_name(member: core_file_uploads.ZipMember) -> str:
    """Return the name a failed file is reported and kept under.

    Args:
        member: The file.

    Returns:
        Its base name, after that of the ZIP inside the archive it is in: two of those may hold the same name.
    """
    base_name = os.path.basename(member.name)
    return base_name if member.nested_in is None else f"{os.path.basename(member.nested_in)}/{base_name}"


def _keep_failed_member(
    archive: core_file_uploads.ZipArchive,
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
            archive.copy(member.name, path)
            with open(path, "rb") as handle:
                storage.save_stream(
                    activity_ingestion_constants.BULK_IMPORT_ERROR_STORAGE_AREA,
                    f"{activity_ingestion_constants.bulk_import_error_prefix(user_id)}{job_id}/{_failed_name(member)}",
                    handle,
                )
    except (
        core_exceptions.DomainError,
        *core_file_uploads.UNREADABLE_MEMBER_ERRORS,
        OSError,
        ValueError,
    ) as err:
        # Best-effort: an escape here would abort the batch for one file's leftovers.
        logger.warning(
            "Bulk import: could not keep a failed file",
            exc_info=err,
            extra=core_logger.context(console=True, user_id=user_id, job_id=job_id),
        )


def _save_progress(
    job_id: uuid.UUID,
    claim_token: uuid.UUID,
    cursor: str | None,
    done: int,
    failed: int,
    skipped: int,
    unmatched: int,
    failed_files: list[activity_ingestion_contracts.FailedFile],
) -> None:
    """Record a bulk import's resume point in its own short transaction.

    Args:
        job_id: The job identifier.
        claim_token: The caller's claim on the job.
        cursor: The last member handled.
        done: Files handled without error so far.
        failed: Files that failed.
        skipped: Of ``done``, the files that added nothing.
        unmatched: Manifest rows of multisport groups that could not be placed on a leg.
        failed_files: The failed files, in order.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    with core_database.SessionLocal() as db:
        activity_ingestion_crud.record_bulk_progress(
            job_id, cursor, done, failed, skipped, unmatched, failed_files, db, claim_token=claim_token
        )
        db.commit()
    logger.debug("Bulk import progress saved", extra=core_logger.context(job_id=job_id, done=done, failed=failed))


def _checkpoint(
    job_id: uuid.UUID,
    claim_token: uuid.UUID,
    cursor: str | None,
    done: int,
    failed: int,
    skipped: int,
    unmatched: int,
    failed_files: list[activity_ingestion_contracts.FailedFile],
) -> None:
    """End a batch that left files over: record progress and release the job's claim.

    Releasing returns the job to ``pending`` so the next batch can claim it. Without
    durable jobs the budget is unbounded, so a batch only reaches here if it stopped
    for another reason, and the next attempt is the stale-job reaper.

    Args:
        job_id: The job identifier.
        claim_token: The caller's claim on the job.
        cursor: The last member handled.
        done: Files handled without error so far.
        failed: Files that failed.
        skipped: Of ``done``, the files that added nothing.
        unmatched: Manifest rows of multisport groups that could not be placed on a leg.
        failed_files: The failed files, in order.

    Raises:
        JobClaimLostError: When the caller no longer holds the job.
    """
    with core_database.SessionLocal() as db:
        activity_ingestion_crud.record_bulk_progress(
            job_id, cursor, done, failed, skipped, unmatched, failed_files, db, claim_token=claim_token, release=True
        )
        db.commit()
    logger.debug("Bulk import batch finished; files left", extra=core_logger.context(job_id=job_id))
