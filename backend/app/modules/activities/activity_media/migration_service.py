"""The activity-media operations the media size data migration needs.

Imported only by ``app/migrations``. Each operation opens its own session, none of which is open during a storage
call, and each write owns its commit, which CRUD never performs.
"""

import uuid

import jasil.providers as platform_providers

import core.database as core_database
import modules.activities.activity_media.constants as activity_media_constants
import modules.activities.activity_media.contracts as activity_media_contracts
import modules.activities.activity_media.crud as activity_media_crud


def count_media_without_size_after(after: uuid.UUID | None) -> int:
    """Count the media records whose size is not known, after a position in id order.

    Args:
        after: Count the records after this id; ``None`` from the first.

    Returns:
        The number of such records.
    """
    with core_database.SessionLocal() as db:
        return activity_media_crud.count_media_without_size_after(after, db)


def list_media_without_size_after(
    after: uuid.UUID | None, limit: int
) -> list[activity_media_contracts.ActivityMediaRecord]:
    """List the media records whose size is not known, in id order after a position.

    Args:
        after: List the records after this id; ``None`` from the first.
        limit: The most records to return.

    Returns:
        The media records.
    """
    with core_database.SessionLocal() as db:
        return activity_media_crud.list_media_without_size_after(after, limit, db)


def fill_media_size(media_path: str, storage: platform_providers.StorageProvider) -> bool:
    """Record the size of a stored media file, read without downloading it.

    Args:
        media_path: The file's key, as listed.
        storage: The blob-storage provider.

    Returns:
        Whether the size was recorded; False when the file is missing, or when its record is gone, names another file
        or got a size meanwhile.

    Raises:
        StorageBackendUnavailableError: When the storage cannot be read.
    """
    stat = storage.stat(activity_media_constants.MEDIA_STORAGE_AREA, media_path)
    if stat is None:
        return False
    with core_database.SessionLocal() as db:
        filled = activity_media_crud.set_missing_media_size(media_path, stat.size, db)
        db.commit()
        return filled
