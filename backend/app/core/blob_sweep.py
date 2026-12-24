"""Storage-side sweeps for blobs that no row owns or names any more.

A cleanup subscriber or a best-effort delete can miss a blob: a dropped event, or a storage failure
after the row changed, leaves nothing that names it. These walk a storage area instead and delete
what is left, as the reconciliation net of the area's owner.

The first sweep deletes keys whose owning row is gone; the second deletes keys no row names; the
third deletes keys past an age, for an area whose blobs expire on their own.

The helpers import no module: the caller supplies the key parser and the lookup. Each opens one
short session per batch for that lookup and closes it before any storage call, so no connection
waits on an object-storage round trip.
"""

import uuid
from collections.abc import Callable, Iterator, Sequence
from itertools import batched
from time import time

import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.database as core_database
import core.logger as core_logger

logger = core_logger.get_logger(__name__)

#: A blob younger than this is never swept, so a blob written moments before its
#: row commits is not mistaken for an orphan.
MIN_AGE_SECONDS = 3600


def delete_blobs(storage: platform_providers.StorageProvider, area: str, keys: Sequence[str]) -> list[str]:
    """Delete each blob, leaving in place one the storage backend cannot delete, and return the keys deleted.

    One warning reports how many could not be deleted, with the first error, so an unavailable storage logs once per
    call rather than once per blob.

    Args:
        storage: The blob-storage provider.
        area: The storage area the keys live in.
        keys: The keys to delete.

    Returns:
        The keys deleted, in the order given.
    """
    deleted: list[str] = []
    first_error: platform_providers.StorageBackendUnavailableError | None = None
    failed = 0
    for key in keys:
        try:
            storage.delete(area, key)
        except platform_providers.StorageBackendUnavailableError as err:
            failed += 1
            first_error = first_error or err
        else:
            deleted.append(key)
    if first_error is not None:
        logger.warning(
            "Could not delete blobs; they are left for the next run",
            exc_info=first_error,
            extra=core_logger.context(area=area, failed=failed),
        )
    return deleted


_BATCH_SIZE = 500


def delete_recorded_blobs(
    storage: platform_providers.StorageProvider,
    area: str,
    list_keys: Callable[[int, Session], list[str]],
    forget_keys: Callable[[list[str], Session], None],
) -> int:
    """Delete the blobs whose keys rows record for deletion, and those rows.

    Works in pages: lists the keys in a short session, deletes their blobs with no session open, then deletes the
    records of the keys the storage deleted. A key the storage could not delete keeps its record for a later call,
    and the call stops after the page that had one, so it ends.

    Args:
        storage: The blob-storage provider.
        area: The storage area the keys live in.
        list_keys: Returns up to the given number of recorded keys, given a session.
        forget_keys: Stages the deletion of the records of the given keys, given a session.

    Returns:
        How many blobs were deleted.
    """
    total = 0
    while True:
        with core_database.SessionLocal() as db:
            keys = list_keys(_BATCH_SIZE, db)
        if not keys:
            return total
        deleted = delete_blobs(storage, area, keys)
        with core_database.SessionLocal() as db:
            forget_keys(deleted, db)
            db.commit()
        total += len(deleted)
        if len(deleted) < len(keys):
            return total


def sweep_orphaned_blobs(
    storage: platform_providers.StorageProvider,
    area: str,
    existing_ids: Callable[[list[uuid.UUID], Session], set[uuid.UUID]],
    owner_id_of: Callable[[str], uuid.UUID | None],
    *,
    prefix: str = "",
    min_age_seconds: int = MIN_AGE_SECONDS,
) -> int:
    """Delete blobs in ``area`` whose owning row no longer exists.

    Args:
        storage: The blob-storage provider.
        area: The storage area to scan.
        existing_ids: Returns which of the given owner ids still exist, given a session.
        owner_id_of: Maps a storage key to its owner's id, or ``None`` for a
            key this sweep does not own (left untouched).
        prefix: Restricts the scan to one key root inside the area.
        min_age_seconds: Skip blobs modified more recently than this.

    Returns:
        The number of blobs deleted.
    """
    cutoff = time() - min_age_seconds
    return sum(
        _delete_orphans(storage, area, batch, existing_ids)
        for batch in batched(_candidates(storage, area, prefix, owner_id_of, cutoff), _BATCH_SIZE, strict=False)
    )


def _candidates(
    storage: platform_providers.StorageProvider,
    area: str,
    prefix: str,
    owner_id_of: Callable[[str], uuid.UUID | None],
    cutoff: float,
) -> Iterator[tuple[str, uuid.UUID]]:
    """Yield ``(key, owner id)`` for old-enough blobs this sweep owns.

    Args:
        storage: The blob-storage provider.
        area: The storage area to scan.
        prefix: Key root to scan.
        owner_id_of: Maps a key to its owner's id, or ``None``.
        cutoff: Epoch seconds; newer blobs are skipped.

    Returns:
        An iterator of ``(key, owner id)``.
    """
    for key, modified in storage.iter_objects(area, prefix):
        owner_id = owner_id_of(key)
        if owner_id is not None and modified <= cutoff:
            yield key, owner_id


def _delete_orphans(
    storage: platform_providers.StorageProvider,
    area: str,
    batch: tuple[tuple[str, uuid.UUID], ...],
    existing_ids: Callable[[list[uuid.UUID], Session], set[uuid.UUID]],
) -> int:
    """Delete the blobs of one batch whose owner is gone.

    Args:
        storage: The blob-storage provider.
        area: The storage area the keys live in.
        batch: ``(key, owner id)`` pairs.
        existing_ids: Returns which of the given owner ids still exist, given a session.

    Returns:
        The number of blobs deleted.
    """
    with core_database.SessionLocal() as db:
        alive = existing_ids(sorted({owner_id for _key, owner_id in batch}), db)
    orphans = [key for key, owner_id in batch if owner_id not in alive]
    return len(delete_blobs(storage, area, orphans))


def sweep_unreferenced_blobs(
    storage: platform_providers.StorageProvider,
    area: str,
    referenced_keys: Callable[[list[str], Session], set[str]],
    *,
    prefix: str = "",
    min_age_seconds: int = MIN_AGE_SECONDS,
) -> int:
    """Delete blobs in ``area`` that no row names.

    A blob the storage backend cannot delete is logged and left for the next run; it does not stop the sweep.

    Args:
        storage: The blob-storage provider.
        area: The storage area to scan.
        referenced_keys: Returns which of the given keys a row still names, given a session.
        prefix: Restricts the scan to one key root inside the area.
        min_age_seconds: Skip blobs modified more recently than this.

    Returns:
        The number of blobs deleted.
    """
    cutoff = time() - min_age_seconds
    old_keys = (key for key, modified in storage.iter_objects(area, prefix) if modified <= cutoff)
    removed = 0
    for batch in batched(old_keys, _BATCH_SIZE, strict=False):
        with core_database.SessionLocal() as db:
            named = referenced_keys(list(batch), db)
        removed += len(delete_blobs(storage, area, [key for key in batch if key not in named]))
    return removed


def sweep_aged_blobs(storage: platform_providers.StorageProvider, area: str, older_than_seconds: float) -> int:
    """Delete blobs in ``area`` last modified more than ``older_than_seconds`` ago.

    A blob the storage backend cannot delete is logged and left for the next run; it does not stop the sweep.

    Args:
        storage: The blob-storage provider.
        area: The storage area to scan.
        older_than_seconds: A blob older than this is removed.

    Returns:
        The number of blobs deleted.
    """
    cutoff = time() - older_than_seconds
    stale = (key for key, modified in storage.iter_objects(area) if modified < cutoff)
    return sum(len(delete_blobs(storage, area, batch)) for batch in batched(stale, _BATCH_SIZE, strict=False))
