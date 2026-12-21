"""The retained-file operations the compression data migration needs.

Imported only by ``app/migrations``. Each operation opens its own session, and storage calls run with no session open.
"""

import uuid
from datetime import datetime

import jasil.providers as platform_providers

import core.blob_sweep as core_blob_sweep
import core.database as core_database
import core.logger as core_logger
import modules.activities.activity_file_storage.constants as activity_file_storage_constants
import modules.activities.activity_file_storage.contracts as activity_file_storage_contracts
import modules.activities.activity_file_storage.crud as activity_file_storage_crud
import modules.activities.activity_file_storage.files as activity_file_storage_files

logger = core_logger.get_logger(__name__)

_AREA = activity_file_storage_constants.ACTIVITY_FILE_STORAGE_AREA


def count_uncompressed_after(after: uuid.UUID | None) -> int:
    """Count the ``attached`` files whose blob is not compressed, after a position in id order.

    Args:
        after: Count the files after this id; ``None`` counts them all.

    Returns:
        How many there are.
    """
    with core_database.SessionLocal() as db:
        return activity_file_storage_crud.count_uncompressed_attached(after, db)


def list_uncompressed_after(
    after: uuid.UUID | None, limit: int
) -> list[activity_file_storage_contracts.ActivityFileRef]:
    """List the ``attached`` files whose blob is not compressed, in id order, after a position.

    Args:
        after: The last id of the previous page, or ``None`` for the first page.
        limit: The most files to return.

    Returns:
        The file references.
    """
    with core_database.SessionLocal() as db:
        return activity_file_storage_crud.list_uncompressed_attached(after, limit, db)


def compress_file(
    ref: activity_file_storage_contracts.ActivityFileRef,
    storage: platform_providers.StorageProvider,
    replaced_at: datetime,
) -> bool:
    """Store a file compressed under its ``files/{file_id}{ext}.gz`` key and repoint its row there.

    The blob is read and written with no session open; the repoint is one short transaction that moves the row only
    while it is still ``attached`` and names the key it was listed with, and records the old key as replaced in the
    same transaction, so a crash never forgets the old blob. When the row no longer matches, the new blob is deleted
    and nothing is recorded. The old blob is left for :func:`delete_replaced_before` to delete once readers that looked
    up the old key are done. A ``processed/`` file moves to ``files/`` in the same step. A storage failure propagates.

    Args:
        ref: The file, as listed by :func:`list_uncompressed_after`.
        storage: The blob-storage provider.
        replaced_at: When the compressed copy replaces the old blob.

    Returns:
        ``True`` when the file was compressed; ``False`` when it was left as it is: its blob is missing, or its row
        changed.
    """
    data = storage.get(_AREA, ref.storage_key)
    if data is None:
        logger.warning(
            "A retained activity file has no blob to compress", extra=core_logger.context(file_id=ref.file_id)
        )
        return False
    new_key = activity_file_storage_files.file_key(ref.file_id, ref.extension)
    storage.save(_AREA, new_key, activity_file_storage_files.encode_blob(new_key, data))
    with core_database.SessionLocal() as db:
        repointed = activity_file_storage_crud.repoint_attached(ref.file_id, ref.storage_key, new_key, db)
        if repointed:
            activity_file_storage_crud.add_replaced_blob(ref.storage_key, replaced_at, db)
        db.commit()
    if not repointed:
        storage.delete(_AREA, new_key)
    return repointed


def delete_replaced_before(before: datetime, storage: platform_providers.StorageProvider) -> int:
    """Delete the old blobs recorded as replaced at or before a time, and their records.

    Works in pages of :data:`activity_file_storage_constants.BATCH_SIZE`: lists the keys in a short session, deletes
    their blobs with no session open, then deletes the records of the keys the storage deleted. A key the storage could
    not delete keeps its record for a later call, and the call stops after the page that had one, so it ends.

    Args:
        before: The latest ``replaced_at`` to delete.
        storage: The blob-storage provider.

    Returns:
        How many blobs were deleted.
    """
    total = 0
    while True:
        with core_database.SessionLocal() as db:
            keys = activity_file_storage_crud.list_replaced_before(
                before, activity_file_storage_constants.BATCH_SIZE, db
            )
        if not keys:
            return total
        deleted = core_blob_sweep.delete_blobs(storage, _AREA, keys)
        with core_database.SessionLocal() as db:
            activity_file_storage_crud.delete_replaced_blobs(deleted, db)
            db.commit()
        total += len(deleted)
        if len(deleted) < len(keys):
            return total


def delete_processed_leftovers(storage: platform_providers.StorageProvider) -> int:
    """Delete the blobs under ``processed/`` that no file row names.

    Every attached file under ``processed/`` has moved to ``files/`` by now, so what is left there is a blob from
    before v0.22 that no activity references: a leg's spare copy of its multisport activity's file, or the copy of a
    file whose bytes another row already held. A key a row still names, a file the walk could not compress, is kept.
    Nothing writes under the prefix any more, so a blob of any age is deleted.

    Args:
        storage: The blob-storage provider.

    Returns:
        How many blobs were deleted.
    """
    return core_blob_sweep.sweep_unreferenced_blobs(
        storage,
        _AREA,
        activity_file_storage_crud.get_named_keys,
        prefix=f"{activity_file_storage_constants.PROCESSED_KEY_PREFIX}/",
        min_age_seconds=0,
    )


def has_replaced_blobs() -> bool:
    """Return whether an old blob is recorded as replaced and not yet deleted.

    Returns:
        ``True`` when at least one is.
    """
    with core_database.SessionLocal() as db:
        return activity_file_storage_crud.has_replaced_blobs(db)
