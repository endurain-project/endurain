"""Convert the stored activity photos to WebP, once an administrator switched that on.

The work runs in bounded passes on the enrichment queue or pool. A pass walks the photos stored in another format in
id order: it writes a WebP copy under a new key and repoints the media row there. A photo the format cannot hold, or
that cannot be read as an image, is marked and keeps its format.

The old blob is not deleted with the repoint: a profile export or a presigned URL that holds the old key must still
find it. The repoint records the key in ``activity_media_replaced_blobs`` in the same transaction, so a crash never
forgets a blob, and a later pass deletes the blobs replaced at least :data:`core.blob_sweep.MIN_AGE_SECONDS` ago.

An hourly tick requests a pass while there is work. It is the net for a lost request, and finds the photos a profile
import restored and the blobs that have aged.
"""

import enum
import time
import uuid
from datetime import UTC, datetime, timedelta

import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.attempt_state as core_attempt_state
import core.blob_sweep as core_blob_sweep
import core.database as core_database
import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import core.logger as core_logger
import modules.activities.activity_media.constants as activity_media_constants
import modules.activities.activity_media.contracts as activity_media_contracts
import modules.activities.activity_media.crud as activity_media_crud
import modules.activities.activity_media.event_publishers as activity_media_event_publishers
import modules.activities.activity_media.service as activity_media_service
import modules.server_settings.integration_service as server_settings_integration

logger = core_logger.get_logger(__name__)

_AREA = activity_media_constants.MEDIA_STORAGE_AREA

#: Held by a pass for as long as it runs, so two passes never overlap.
LOCK_NAME = "activity_photo_webp_conversion"

#: How long after its latest pass began a conversion counts as running, so the hourly tick does not start another
#: beside it. Longer than a pass and its wait in the queue, and shorter than the tick's interval, so the tick resumes a
#: conversion that stopped.
_RUNNING_SECONDS = 1800
_RUNNING_KEY = core_attempt_state.key("activity_media", "webp_conversion", "running")

#: Photos listed at a time.
_BATCH_SIZE = 100


class _Outcome(enum.Enum):
    """What became of one photo.

    Attributes:
        CONVERTED: The media row names a WebP copy.
        UNSUPPORTED: The photo cannot be converted and is marked.
        GONE: The media row was deleted meanwhile.
        FAILED: The photo stays due: its blob is missing, or the storage refused it.
    """

    CONVERTED = enum.auto()
    UNSUPPORTED = enum.auto()
    GONE = enum.auto()
    FAILED = enum.auto()


def _replaced_cutoff(now: datetime) -> datetime:
    return now - timedelta(seconds=core_blob_sweep.MIN_AGE_SECONDS)


def _is_running(state: platform_providers.StateProvider) -> bool:
    """Return whether a conversion is under way; False while the state is out of reach, as the lock still holds."""
    try:
        return state.get(_RUNNING_KEY) is not None
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning("Could not read whether a photo conversion runs; requesting a pass", exc_info=err)
        return False


def _set_running(running: bool, state: platform_providers.StateProvider) -> None:
    try:
        if running:
            state.set(_RUNNING_KEY, b"1", ttl_seconds=_RUNNING_SECONDS)
        else:
            state.delete(_RUNNING_KEY)
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning("Could not record whether a photo conversion runs", exc_info=err)


def request_conversion(now: datetime, state: platform_providers.StateProvider, db: Session) -> None:
    """Ask for a pass while photos are to be converted or replaced blobs to be deleted, unless passes are under way.

    Nothing is converted here. The request is named after the hour it is made in, so requests made within one hour
    queue a single pass between them.

    Args:
        now: The current time, which names the request and dates the blobs to delete.
        state: The platform state provider.
        db: Database session the request is published with.
    """
    if not server_settings_integration.is_activity_photos_webp_enabled(db) or not (
        activity_media_crud.has_media_due_for_webp(db)
        or activity_media_crud.list_replaced_before(_replaced_cutoff(now), 1, db)
    ):
        logger.debug("Photo conversion not requested: it has no work")
        return
    if _is_running(state):
        logger.debug("Photo conversion not requested: it is under way")
        return
    activity_media_event_publishers.publish_webp_conversion_requested(
        db, commit=db.commit, event_id=f"activity-photo-webp-{now.astimezone(UTC):%Y%m%d%H}"
    )
    logger.debug("Photo conversion: requested a pass")


def request_next_pass(db: Session) -> None:
    """Ask for the pass that takes up what the one just run left.

    Args:
        db: Database session the request is published with.
    """
    activity_media_event_publishers.publish_webp_conversion_requested(db, commit=db.commit)
    logger.debug("Photo conversion: requested the next pass")


def run_pass(
    storage: platform_providers.StorageProvider,
    state: platform_providers.StateProvider,
    clock: platform_providers.ClockProvider,
    time_budget: float,
) -> bool:
    """Delete the replaced blobs that have aged, then convert photos until none is due or the time budget is spent.

    At least one photo is tried per pass. The caller holds :data:`LOCK_NAME`.

    Args:
        storage: The blob-storage provider.
        state: The platform state provider.
        clock: The platform clock, which dates the replaced blobs.
        time_budget: Seconds after which to stop.

    Returns:
        True when photos may be left and the caller must run another pass. False when none is due, or when every photo
        of the pass failed, which leaves them to the hourly request.

    Raises:
        StorageBackendUnavailableError: When the storage is out of reach; the photo it hit stays due.
    """
    deadline = time.monotonic() + time_budget
    _set_running(True, state)
    cutoff = _replaced_cutoff(clock.now())
    removed = core_blob_sweep.delete_recorded_blobs(
        storage,
        _AREA,
        lambda limit, db: activity_media_crud.list_replaced_before(cutoff, limit, db),
        activity_media_crud.delete_replaced_blobs,
    )
    counts = dict.fromkeys(_Outcome, 0)
    finished = _convert_photos(storage, clock, deadline, counts)
    work_left = not finished and sum(counts.values()) > counts[_Outcome.FAILED]
    if not work_left:
        _set_running(False, state)
    if removed or sum(counts.values()):
        logger.info(
            "Activity photo conversion pass finished",
            extra=core_logger.context(
                {outcome.name.lower(): count for outcome, count in counts.items()}, removed=removed, work_left=work_left
            ),
        )
    return work_left


def _convert_photos(
    storage: platform_providers.StorageProvider,
    clock: platform_providers.ClockProvider,
    deadline: float,
    counts: dict[_Outcome, int],
) -> bool:
    """Convert the photos that are due one at a time, counting what became of each.

    Args:
        storage: The blob-storage provider.
        clock: The platform clock.
        deadline: The ``time.monotonic()`` after which to stop.
        counts: The pass's counts; updated in place.

    Returns:
        Whether every photo that was due has been tried.
    """
    position: uuid.UUID | None = None
    while True:
        with core_database.SessionLocal() as db:
            photos = activity_media_crud.list_media_due_for_webp(position, _BATCH_SIZE, db)
        if not photos:
            return True
        for photo in photos:
            counts[_convert_photo(photo, storage, clock)] += 1
            position = photo.id
            if time.monotonic() >= deadline:
                return False


def _convert_photo(
    photo: activity_media_contracts.ActivityMediaRecord,
    storage: platform_providers.StorageProvider,
    clock: platform_providers.ClockProvider,
) -> _Outcome:
    """Store one photo as WebP and repoint its row, with no session open while the blob is read, encoded or written.

    Args:
        photo: The media record, as listed.
        storage: The blob-storage provider.
        clock: The platform clock.

    Returns:
        What became of the photo.

    Raises:
        StorageBackendUnavailableError: When the storage is out of reach, rather than refusing this photo.
    """
    context = core_logger.context(media_id=photo.id, activity_id=photo.activity_id)
    new_key = activity_media_service.new_webp_key(photo.activity_id)
    try:
        data = storage.get(_AREA, photo.media_path)
        if data is None:
            logger.warning("A photo to convert has no blob behind its key; it is tried again later", extra=context)
            return _Outcome.FAILED
        webp = _encode(data, context)
        if webp is not None:
            storage.save(_AREA, new_key, webp, core_file_uploads.IMAGE_CONTENT_TYPES[".webp"])
    except platform_providers.StorageBackendUnavailableError as err:
        if platform_providers.is_storage_unavailable(err):
            raise
        logger.warning("The storage refused a photo to convert; it is tried again later", exc_info=err, extra=context)
        return _Outcome.FAILED

    with core_database.SessionLocal() as db:
        if webp is None:
            activity_media_crud.mark_webp_unsupported(photo.id, db)
            outcome = _Outcome.UNSUPPORTED
        elif activity_media_crud.replace_media_blob(photo.id, photo.media_path, new_key, len(webp), clock.now(), db):
            outcome = _Outcome.CONVERTED
        else:
            outcome = _Outcome.GONE
        db.commit()
    if outcome is _Outcome.GONE:
        core_blob_sweep.delete_blobs(storage, _AREA, [new_key])
    logger.debug("Handled a photo to convert", extra=context | {"outcome": outcome.name.lower()})
    return outcome


def _encode(data: bytes, context: dict[str, object]) -> bytes | None:
    """Encode a stored photo as WebP, or return ``None`` when it cannot be, which no later attempt changes."""
    try:
        webp = core_file_uploads.encode_webp(data)
    except (core_exceptions.DomainError, OSError, ValueError) as err:
        logger.warning("A photo cannot be converted to WebP and keeps its format", exc_info=err, extra=context)
        return None
    if webp is None:
        logger.info("A photo is too large for WebP and keeps its format", extra=context)
    return webp
