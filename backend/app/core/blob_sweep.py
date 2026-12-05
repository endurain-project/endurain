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
from collections.abc import Callable, Iterator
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

_BATCH_SIZE = 500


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
    for key in orphans:
        storage.delete(area, key)
    return len(orphans)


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
        for key in batch:
            if key in named:
                continue
            try:
                storage.delete(area, key)
            except platform_providers.StorageBackendUnavailableError as err:
                logger.warning(
                    "Could not delete an unreferenced blob", exc_info=err, extra=core_logger.context(area=area)
                )
            else:
                removed += 1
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
    stale = [key for key, modified in storage.iter_objects(area) if modified < cutoff]
    removed = 0
    for key in stale:
        try:
            storage.delete(area, key)
        except platform_providers.StorageBackendUnavailableError as err:
            logger.warning("Could not delete a stale blob", exc_info=err, extra=core_logger.context(area=area))
        else:
            removed += 1
    return removed
