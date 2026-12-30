"""Lifecycle of the retained activity source files: stage, attach, release, sweep and erase.

A file row moves ``pending`` (row and blob written, no activity yet) to ``attached`` (an activity references it) to
``deleting`` (the blob, then the row, are being removed). Every step that touches storage runs with no database
session open: a short transaction decides, the blob call follows, and a second short transaction records it.
"""

import time
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.blob_sweep as core_blob_sweep
import core.database as core_database
import core.exceptions as core_exceptions
import core.hashing as core_hashing
import core.logger as core_logger
import core.pagination as core_pagination
import core.sync as core_sync
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_file_storage.constants as activity_file_storage_constants
import modules.activities.activity_file_storage.contracts as activity_file_storage_contracts
import modules.activities.activity_file_storage.crud as activity_file_storage_crud
import modules.activities.activity_file_storage.files as activity_file_storage_files

logger = core_logger.get_logger(__name__)

_AREA = activity_file_storage_constants.ACTIVITY_FILE_STORAGE_AREA
_State = activity_file_storage_constants.ActivityFileState


def stage_file(
    user_id: uuid.UUID,
    sha256: str,
    extension: str,
    data: bytes,
    storage: platform_providers.StorageProvider,
) -> activity_file_storage_contracts.StagedFile:
    """Record a user's file and store its blob, ready for an activity to attach it.

    The row is committed in its own short transaction before the blob is written, so no session is open across the
    storage call. Bytes the user already retained take the existing row and, when it is attached, write its blob only
    when storage lost it, so uploading the same file again restores it. A row taken again is held by every upload that
    took it: the creator's :func:`release_unattached` leaves it, so a blob written after that call never lacks its row.

    Args:
        user_id: The owner.
        sha256: Hex SHA-256 of ``data``.
        extension: The file's extension, e.g. ``".fit"``.
        data: The raw (already decompressed) file bytes. The blob is stored as the row's key says: gzip-compressed
            under a ``.gz`` key, as is under the older key of a row taken again.
        storage: The blob-storage provider.

    Returns:
        The file, and whether this call created its row.
    """
    with core_database.SessionLocal() as db:
        ref, state, created = activity_file_storage_crud.take_live_file(user_id, sha256, extension, len(data), db)
        db.commit()
    if state != _State.ATTACHED or not storage.exists(_AREA, ref.storage_key):
        storage.save(_AREA, ref.storage_key, activity_file_storage_files.encode_blob(ref.storage_key, data))
    logger.debug(
        "Staged the activity source file",
        extra=core_logger.context(file_id=ref.file_id, user_id=user_id, created=created),
    )
    return activity_file_storage_contracts.StagedFile(ref=ref, created=created)


def mark_attached(file_id: uuid.UUID, db: Session) -> None:
    """Stage a file row as referenced by the activity the caller is storing; the caller commits.

    Args:
        file_id: The file row.
        db: Database session, in the transaction that stores the activity.

    Raises:
        StagedFileReleasedError: When the row is gone or being deleted, so the caller runs again and stages a new row.
    """
    if not activity_file_storage_crud.mark_attached(file_id, db):
        logger.debug("The activity source file row is no longer live", extra=core_logger.context(file_id=file_id))
        raise core_exceptions.StagedFileReleasedError("The activity source file was released before it was attached")


def release_unattached(file_id: uuid.UUID, storage: platform_providers.StorageProvider) -> None:
    """Remove a row this caller created and no activity ended up referencing, with its blob.

    Only the creator calls it. Two uploads of the same bytes share one row, and the later one writes the blob after
    its own transaction committed, so the row is released only while no other upload took it since the creator
    created it (:func:`~activity_file_storage_crud.mark_untaken_deleting`, atomic with that take). A row another
    upload holds stays ``pending``: that upload attaches it, or the sweep removes it, blob included, once nothing
    touches it for a day.

    Args:
        file_id: The file row.
        storage: The blob-storage provider.
    """
    with core_database.SessionLocal() as db:
        released = activity_file_storage_crud.mark_untaken_deleting(file_id, db)
        db.commit()
    if not released:
        logger.debug(
            "Kept an unattached activity source file another upload holds", extra=core_logger.context(file_id=file_id)
        )
        return
    logger.debug("Released an unattached activity source file", extra=core_logger.context(file_id=file_id))
    delete_deleting_file(file_id, storage)


def mark_unreferenced(file_id: uuid.UUID, db: Session) -> None:
    """Stage ``deleting`` for a file no activity references now, in the transaction that dropped the reference.

    A crash after the caller commits leaves a ``deleting`` row the sweep finishes, where the removal that follows
    the commit (:func:`delete_deleting_file`) would leave an ``attached`` row nothing names. A file another activity
    still references stays ``attached``. The caller commits.

    Args:
        file_id: The file row the caller's transaction stopped referencing.
        db: Database session, in that transaction.
    """
    _mark_unreferenced([file_id], db)


def release_unreferenced(file_id: uuid.UUID, storage: platform_providers.StorageProvider) -> None:
    """Remove a file whose activity was deleted, unless another activity still references it.

    The ``activity.deleted`` cleanup. Raises on a storage failure so the durable runner retries, and a retry that finds
    the row already ``deleting`` finishes the removal.

    Args:
        file_id: The file row the deleted activity referenced.
        storage: The blob-storage provider.
    """
    with core_database.SessionLocal() as db:
        marked = _mark_unreferenced([file_id], db)
        db.commit()
    logger.debug(
        "Released the activity source file of a deleted activity",
        extra=core_logger.context(file_id=file_id, unreferenced=bool(marked)),
    )
    delete_deleting_file(file_id, storage)


def delete_deleting_file(file_id: uuid.UUID, storage: platform_providers.StorageProvider) -> None:
    """Delete the blob of a row that is ``deleting``, then the row.

    Args:
        file_id: The file row; one that is gone or in another state is left alone.
        storage: The blob-storage provider.
    """
    with core_database.SessionLocal() as db:
        ref = activity_file_storage_crud.get_deleting_ref(file_id, db)
    if ref is None:
        logger.debug("No activity source file to delete", extra=core_logger.context(file_id=file_id))
        return
    storage.delete(_AREA, ref.storage_key)
    with core_database.SessionLocal() as db:
        activity_file_storage_crud.delete_files([file_id], db, state=_State.DELETING)
        db.commit()
    logger.debug("Deleted the activity source file", extra=core_logger.context(file_id=file_id))


def _mark_unreferenced(file_ids: Sequence[uuid.UUID], db: Session) -> list[uuid.UUID]:
    """Stage ``deleting`` for the ``attached`` rows no activity references.

    The rows are locked first, so an upload that is attaching to one finishes before the references are read.

    Args:
        file_ids: The file rows.
        db: Database session; the caller commits.

    Returns:
        The ids that moved.
    """
    attached = activity_file_storage_crud.lock_attached(file_ids, db)
    referenced = activity_integration.filter_referenced_file_ids(attached, db)
    unreferenced = [file_id for file_id in attached if file_id not in referenced]
    activity_file_storage_crud.mark_deleting(unreferenced, _State.ATTACHED, db)
    return unreferenced


def sweep(storage: platform_providers.StorageProvider) -> int:
    """Resolve the rows a crash or a lost event left behind, with no storage listing.

    Moves ``pending`` rows older than a day to ``deleting``, and the ``attached`` rows no activity references among
    the files of the activities deleted within :data:`~activity_file_storage_constants.DELETION_WINDOW`, whose
    tombstones name them. Then deletes the blob and the row of every ``deleting`` row. The work is proportional to the
    pending rows and the recent deletions, not to the files kept. A blob the storage cannot delete is logged and its
    row stays for the next run.

    Args:
        storage: The blob-storage provider.

    Returns:
        How many files were deleted.
    """
    cutoff = datetime.now(UTC) - activity_file_storage_constants.SWEEP_MIN_AGE
    batch = activity_file_storage_constants.BATCH_SIZE
    while True:
        with core_database.SessionLocal() as db:
            moved = activity_file_storage_crud.claim_stale_pending(cutoff, batch, db)
            db.commit()
        if moved < batch:
            break
    deleted_since = datetime.now(UTC) - activity_file_storage_constants.DELETION_WINDOW
    after: core_sync.Position | None = None
    while True:
        with core_database.SessionLocal() as db:
            page = activity_integration.list_deleted_file_ids(deleted_since, after, batch, db)
            file_ids = list(dict.fromkeys(file_id for _position, file_id in page))
            # Only the rows no activity references are locked, and their references read again under the lock.
            referenced = activity_integration.filter_referenced_file_ids(file_ids, db)
            _mark_unreferenced([file_id for file_id in file_ids if file_id not in referenced], db)
            db.commit()
        if len(page) < batch:
            break
        after = page[-1][0]
    removed = _delete_deleting_files(storage)
    logger.debug("Swept the retained activity source files", extra=core_logger.context(removed=removed))
    return removed


def expire_files(max_age: timedelta, analysis_version: int) -> int:
    """Move the retained files stored for longer than ``max_age`` to ``deleting``, after clearing their activities.

    A file is aged from the creation of its row. One short transaction per page, taking its locks activities first,
    then file rows, the order a recompute from a better source takes them (the activity, then its old file row), so
    the two never wait on each other in a cycle: the activities that reference the files drop the reference, except
    those of a file an activity still below ``analysis_version`` references, which the reprocess needs; the file rows
    are then locked, so an upload that is attaching to one finishes before its references are read; and the files no
    activity references move to ``deleting``. No storage is called, so the caller deletes the blobs afterwards
    (:func:`sweep`).

    Args:
        max_age: How old a file must be to expire; zero expires every stored file.
        analysis_version: The current analysis version.

    Returns:
        How many files were marked.
    """
    cutoff = datetime.now(UTC) - max_age
    batch = activity_file_storage_constants.BATCH_SIZE
    marked = 0
    after: tuple[datetime, uuid.UUID] | None = None
    while True:
        with core_database.SessionLocal() as db:
            page = activity_file_storage_crud.list_attached_created_before(cutoff, after, batch, db)
            released = activity_integration.release_file_references(
                [file_id for _created_at, file_id in page], analysis_version, db
            )
            attached = activity_file_storage_crud.lock_attached(sorted(released), db)
            referenced = activity_integration.filter_referenced_file_ids(attached, db)
            marked += activity_file_storage_crud.mark_deleting(
                [file_id for file_id in attached if file_id not in referenced], _State.ATTACHED, db
            )
            db.commit()
        if len(page) < batch:
            break
        after = page[-1]
    logger.debug("Expired the retained activity source files", extra=core_logger.context(marked=marked))
    return marked


def _delete_deleting_files(storage: platform_providers.StorageProvider) -> int:
    """Delete the blob and then the row of every ``deleting`` row, a page at a time.

    Args:
        storage: The blob-storage provider.

    Returns:
        How many files were deleted.
    """
    batch = activity_file_storage_constants.BATCH_SIZE
    removed = 0

    def deleting_page(after_id: uuid.UUID | None) -> list[activity_file_storage_contracts.ActivityFileRef]:
        with core_database.SessionLocal() as db:
            return activity_file_storage_crud.list_deleting(after_id, batch, db)

    for page in core_pagination.iter_keyset_pages(deleting_page, lambda ref: ref.file_id, page_size=batch):
        # A blob the storage cannot delete keeps its row, so the next run retries it.
        removed_keys = set(core_blob_sweep.delete_blobs(storage, _AREA, [ref.storage_key for ref in page]))
        deleted = [ref.file_id for ref in page if ref.storage_key in removed_keys]
        with core_database.SessionLocal() as db:
            activity_file_storage_crud.delete_files(deleted, db, state=_State.DELETING)
            db.commit()
        removed += len(deleted)
    logger.debug("Deleted the retained activity files marked deleting", extra=core_logger.context(removed=removed))
    return removed


def erase_user_files(
    user_id: uuid.UUID, storage: platform_providers.StorageProvider, time_budget: float | None
) -> bool:
    """Delete every retained file a user has, in whatever state, with its row, a batch at a time.

    Account erasure runs it once the user's activities are gone and before the user row is deleted. A storage
    failure propagates so the deletion job runs again. At least one batch runs, so every pass makes progress.

    A row is deleted only while it still names the key whose blob was deleted. The compression walk repoints a row to
    its ``.gz`` key; a row repointed after it was listed stays, and the next batch lists it again with its new key,
    deleting that blob and then the row. Every batch deletes the rows it listed or leaves a row that a later batch
    lists with a new key, and a row is repointed at most once, so the loop ends.

    Args:
        user_id: The user.
        storage: The blob-storage provider.
        time_budget: Seconds after which to stop, or ``None`` to delete them all.

    Returns:
        True when the time budget ran out with files possibly left; False when none are.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    removed = 0
    while True:
        with core_database.SessionLocal() as db:
            refs = activity_file_storage_crud.list_user_files(user_id, activity_file_storage_constants.BATCH_SIZE, db)
        if not refs:
            logger.debug(
                "Erased the retained files of a user", extra=core_logger.context(user_id=user_id, count=removed)
            )
            return False
        for ref in refs:
            storage.delete(_AREA, ref.storage_key)
        with core_database.SessionLocal() as db:
            activity_file_storage_crud.delete_files_at_keys(refs, db)
            db.commit()
        removed += len(refs)
        if deadline is not None and time.monotonic() >= deadline:
            logger.debug(
                "Erased a share of the retained files of a user",
                extra=core_logger.context(user_id=user_id, count=removed),
            )
            return True


def resolve_refs(
    file_ids: Sequence[uuid.UUID], db: Session
) -> dict[uuid.UUID, activity_file_storage_contracts.ActivityFileRef]:
    """Return the references of the given file rows.

    Args:
        file_ids: The file rows.
        db: Database session.

    Returns:
        The reference by id; a missing row is absent.
    """
    return activity_file_storage_crud.get_refs(file_ids, db)


def read_file(
    ref: activity_file_storage_contracts.ActivityFileRef, storage: platform_providers.StorageProvider
) -> tuple[str, bytes] | None:
    """Read a retained source file.

    Args:
        ref: The file row.
        storage: The blob-storage provider.

    Returns:
        The file's ``(extension, data)`` with the data uncompressed, or ``None`` when its blob is missing.
    """
    data = storage.get(_AREA, ref.storage_key)
    if data is None:
        logger.warning("A retained activity file has no blob", extra=core_logger.context(file_id=ref.file_id))
        return None
    return ref.extension, activity_file_storage_files.decode_blob(ref.storage_key, data)


def has_blob(ref: activity_file_storage_contracts.ActivityFileRef, storage: platform_providers.StorageProvider) -> bool:
    """Return whether a file row's blob is in storage.

    Args:
        ref: The file row.
        storage: The blob-storage provider.

    Returns:
        ``True`` when the blob is stored under the row's key.
    """
    return storage.exists(_AREA, ref.storage_key)


def restore_blob(
    ref: activity_file_storage_contracts.ActivityFileRef, data: bytes, storage: platform_providers.StorageProvider
) -> bool:
    """Write a file row's bytes back under its key, for a row whose blob was lost.

    Opens no session: the row already names the key, and only bytes with the row's SHA-256 are written.

    Args:
        ref: The file row.
        data: The file's uncompressed bytes, fetched again from where it came from. The blob is written as the row's
            key says.
        storage: The blob-storage provider.

    Returns:
        ``True`` when the bytes are the row's and were written, ``False`` when they differ and nothing was written.
    """
    if core_hashing.sha256_hex(data) != ref.sha256:
        return False
    storage.save(_AREA, ref.storage_key, activity_file_storage_files.encode_blob(ref.storage_key, data))
    logger.info("Restored the blob of a retained activity file", extra=core_logger.context(file_id=ref.file_id))
    return True
