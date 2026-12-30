"""Application logic for activity media (photos attached to an activity).

Owns everything that is not persistence: the ownership checks, the
server-generated storage key, writing the validated upload through the platform
``StorageProvider``, and removing the blob when the record goes away. ``crud.py``
is pure persistence and the router is a thin HTTP adapter, so the ownership rule
lives here once.

Blobs go through the ``StorageProvider``, the same as thumbnails and retained
source files: photos survive on object storage and are reachable only through
the token-gated route, not pinned to one node's disk.
"""

import re
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC
from pathlib import PurePosixPath
from zoneinfo import ZoneInfo

import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.blob_sweep as core_blob_sweep
import core.database as core_database
import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import core.hashing as core_hashing
import core.logger as core_logger
import core.pagination as core_pagination
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_media.constants as activity_media_constants
import modules.activities.activity_media.contracts as activity_media_contracts
import modules.activities.activity_media.crud as activity_media_crud
import modules.activities.activity_media.schema as activity_media_schema
import modules.activities.activity_media.signing as activity_media_signing
import modules.server_settings.integration_service as server_settings_integration
import modules.users.users.integration_service as users_integration

logger = core_logger.get_logger(__name__)

#: The activity flag that hides its photos from everyone but its owner.
_HIDE_ATTR = "hide_photos"

# A stored key is ``{activity_id}_{suffix}`` with the canonical lowercase UUID layout; ``suffix`` is a flat file
# name. Any other key never matches.
_FLAT_SUFFIX_PATTERN = re.compile(r"[^/\\]+")
_MEDIA_KEY_PATTERN = re.compile(
    r"(?P<activity_id>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})_(?P<suffix>[^/\\]+)"
)


def _key_prefix(activity_id: uuid.UUID) -> str:
    """Return the prefix shared by every storage key of one activity.

    ``activity_id`` is a UUID, so the prefix carries no metacharacters. The
    trailing underscore ends the id, so one activity's prefix never matches another's keys.

    Args:
        activity_id: ID of the activity the media belongs to.

    Returns:
        The key prefix, ``"{activity_id}_"``.
    """
    return f"{activity_id}_"


def media_key(activity_id: uuid.UUID, suffix: str) -> str:
    """Return the storage key for ``suffix`` under an activity.

    Args:
        activity_id: ID of the activity the media belongs to.
        suffix: The flat file name following the activity prefix.

    Returns:
        The storage key, ``"{activity_id}_{suffix}"``.
    """
    return f"{_key_prefix(activity_id)}{suffix}"


def _require_owned_activity(activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> None:
    """Raise :class:`NotFoundError` unless ``requester_user_id`` owns ``activity_id``.

    "Not found" rather than "forbidden" so a caller cannot use the media endpoints
    to probe which activity ids exist.

    Args:
        activity_id: The activity the media belongs to.
        requester_user_id: The authenticated user.
        db: Database session.

    Raises:
        NotFoundError: When the activity does not exist or is not owned by the
            user.
    """
    if not activity_integration.owns_activity(activity_id, requester_user_id, db):
        logger.debug(
            "Rejected activity media access for an activity the caller does not own",
            extra=core_logger.context(activity_id=activity_id, requester_user_id=requester_user_id),
        )
        raise core_exceptions.NotFoundError("Activity not found")


def _build_storage_key(activity_id: uuid.UUID, original_name: str | None) -> str:
    """Build a storage key for an uploaded media file.

    The original filename is reduced to its basename and its extension checked
    against the allow-list; the key itself is generated server-side, so a hostile
    filename is never used to address a blob nor echoed back.

    Args:
        activity_id: ID of the activity the media belongs to.
        original_name: Original upload filename.

    Returns:
        A key of the form ``"{activity_id}_{uuid}{ext}"``. The ``{activity_id}_``
        prefix is what lets the deletion cleanup find every blob for an activity
        after its rows have cascaded away.

    Raises:
        UnsupportedMediaTypeError: When the extension is not allowed.
    """
    base_name = PurePosixPath(original_name or "").name
    extension = PurePosixPath(base_name).suffix.lower()

    if extension not in core_file_uploads.IMAGE_CONTENT_TYPES:
        logger.debug(
            "Rejected an activity media upload with an unsupported extension",
            extra=core_logger.context(activity_id=activity_id, extension=extension or None),
        )
        raise core_exceptions.UnsupportedMediaTypeError("Unsupported media file type")

    return media_key(activity_id, f"{uuid.uuid4().hex}{extension}")


def new_webp_key(activity_id: uuid.UUID) -> str:
    """Return a new storage key for a WebP photo of an activity.

    Args:
        activity_id: ID of the activity the media belongs to.

    Returns:
        A key of the form ``"{activity_id}_{uuid}.webp"``.
    """
    return media_key(activity_id, f"{uuid.uuid4().hex}.webp")


def _content_type_for(storage_key: str) -> str:
    """Return the media type implied by a storage key's extension.

    Derived from the server-generated key rather than the client's
    ``Content-Type`` header, which is unvalidated and would otherwise become the
    stored object's metadata (a ``.jpg`` uploaded as ``text/html``).

    Args:
        storage_key: The key the blob is stored under. New keys carry an extension
            checked against :data:`core.file_uploads.IMAGE_CONTENT_TYPES`.

    Returns:
        The ``image/*`` media type of an accepted extension; ``application/octet-stream`` for a key stored
        under an extension no longer accepted, so it is served as a download rather than rendered.
    """
    return core_file_uploads.IMAGE_CONTENT_TYPES.get(
        PurePosixPath(storage_key).suffix.lower(), "application/octet-stream"
    )


def _cleanup_orphaned_blob(
    storage: platform_providers.StorageProvider, storage_key: str, activity_id: uuid.UUID
) -> None:
    """Best-effort delete of a blob whose database row was never created.

    Args:
        storage: The storage provider the blob was saved through.
        storage_key: The key to remove.
        activity_id: The activity it was being attached to, for the log context.
    """
    try:
        storage.delete(activity_media_constants.MEDIA_STORAGE_AREA, storage_key)
    except platform_providers.StorageBackendUnavailableError as storage_err:
        logger.warning(
            "Failed to clean up an orphaned activity media blob",
            exc_info=storage_err,
            extra=core_logger.context(activity_id=activity_id, storage_key=storage_key),
        )


def get_used_bytes(user_id: uuid.UUID, db: Session) -> int:
    """Return how many bytes the media of a user's activities takes.

    Args:
        user_id: The user.
        db: Database session.

    Returns:
        The bytes; media whose size is not known counts as 0.
    """
    return activity_media_crud.sum_media_size(activity_integration.select_activity_ids_of_user(user_id), db)


def _is_quota_reached(user_id: uuid.UUID, db: Session) -> bool:
    """Return whether an account's media has reached its quota, so it may not store more.

    Args:
        user_id: The account.
        db: Database session.

    Returns:
        True when the account has a quota and its media takes at least as much.
    """
    quota = users_integration.get_account_limits(user_id, db).media_quota_bytes
    return quota is not None and get_used_bytes(user_id, db) >= quota


def _read_capture(activity_id: uuid.UUID, data: bytes, db: Session) -> activity_media_contracts.ActivityMediaCapture:
    """Read where and when a photo was taken, before its metadata is dropped.

    A camera that writes no offset gives its local time, which is read in the zone the activity was recorded in; without
    that zone the instant is unknown and left out.

    Args:
        activity_id: The activity the photo is attached to.
        data: The image bytes as received.
        db: Database session.

    Returns:
        The place and the time, as far as they are known.
    """
    capture = core_file_uploads.read_photo_capture(data)
    taken_at = capture.taken_at
    if taken_at is not None and taken_at.tzinfo is None:
        activity = activity_integration.get_activity(activity_id, db)
        zone = activity.timezone if activity is not None else None
        taken_at = taken_at.replace(tzinfo=ZoneInfo(zone)).astimezone(UTC) if zone is not None else None
    return activity_media_contracts.ActivityMediaCapture(
        latitude=capture.latitude, longitude=capture.longitude, taken_at=taken_at
    )


def _fill_in_capture(
    existing: activity_media_contracts.ActivityMediaRecord, data: bytes, db: Session
) -> activity_media_contracts.ActivityMediaRecord:
    """Stage where and when a stored photo was taken, when its original says so and the record does not.

    A photo stored before this was kept has a file without metadata, so its original is the only source of it.

    Args:
        existing: The stored record.
        data: The bytes of the original, received again.
        db: Database session; the caller commits.

    Returns:
        The record as it is now.
    """
    if existing.latitude is not None or existing.taken_at is not None:
        return existing
    capture = _read_capture(existing.activity_id, data, db)
    if capture.latitude is None and capture.taken_at is None:
        return existing
    activity_media_crud.set_media_capture(existing.id, capture, db)
    activity_integration.touch_activity(existing.activity_id, db)
    logger.info(
        "Filled in where and when a stored photo was taken",
        extra=core_logger.context(activity_id=existing.activity_id, media_id=existing.id),
    )
    return existing.model_copy(update=capture.model_dump())


def _persist_media_bytes(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    original_filename: str | None,
    data: bytes,
    storage: platform_providers.StorageProvider,
    db: Session,
) -> activity_media_contracts.ActivityMediaRecord:
    """Store validated image bytes without their metadata, no-op'ing a byte-for-byte repeat.

    Shared by the multipart upload and server-side ingestion paths — both hand
    over already-validated bytes for one activity, and neither should create a
    second row for a photo already stored there (a retried upload, or a Strava
    bulk-export re-run reprocessing files it already imported).

    The duplicate check and the recorded hash use the bytes as received, before the metadata is
    stripped, so a re-import of the same original photo is recognised, including one stored before
    the strip existed. Where and when the photo was taken is kept on the row, and a photo stored without
    it takes it from a repeat of its original. The blob holds the stripped bytes, as WebP when the server
    settings say so and the format can hold the photo.

    The account's quota is checked once, before the photo is encoded, so its media may pass the quota by the photos
    that were let in.

    Args:
        activity_id: The activity to attach the media to.
        user_id: The activity's owner, whose quota applies.
        original_filename: Source filename, used only for its extension.
        data: Validated image bytes.
        storage: The blob-storage provider.
        db: Database session.

    Returns:
        The stored record — freshly created, or the existing one when the exact
        same bytes were already stored for this activity.

    Raises:
        UnsupportedMediaTypeError: For an unsupported extension.
        InvalidInputError: If the bytes are not a decodable image.
        QuotaExceededError: When the owner's media has reached its quota.
        ConflictError: On a ``media_path`` collision (astronomically unlikely —
            the key is a server-generated UUID — so not a content duplicate).
    """
    content_hash = core_hashing.sha256_hex(data)
    existing = activity_media_crud.get_activity_media_by_content_hash(activity_id, content_hash, db)
    if existing is not None:
        existing = _fill_in_capture(existing, data, db)
        # The caller may go on to file I/O, so the transaction must not keep the connection.
        db.commit()
        logger.debug(
            "Skipping re-store: identical media already stored for this activity",
            extra=core_logger.context(activity_id=activity_id, media_id=existing.id),
        )
        return existing

    storage_key = _build_storage_key(activity_id, original_filename)
    if _is_quota_reached(user_id, db):
        logger.warning(
            "Refused activity media: the account has reached its quota",
            extra=core_logger.context(activity_id=activity_id, user_id=user_id),
        )
        raise core_exceptions.QuotaExceededError
    stores_webp = server_settings_integration.is_activity_photos_webp_enabled(db)
    capture = _read_capture(activity_id, data, db)
    # The reads above hold a pooled connection until the transaction ends; encoding the photo takes seconds and the
    # write is slow on object storage, and the row is committed after them either way.
    db.commit()
    stored = core_file_uploads.encode_webp(data) if stores_webp else None
    if stored is None:
        stored = core_file_uploads.strip_image_metadata(data)
    else:
        storage_key = new_webp_key(activity_id)
    storage.save(activity_media_constants.MEDIA_STORAGE_AREA, storage_key, stored, _content_type_for(storage_key))

    try:
        record = activity_media_crud.create_activity_media(
            activity_id, storage_key, db, content_hash=content_hash, size_bytes=len(stored), capture=capture
        )
        activity_integration.touch_activity(activity_id, db)
        db.commit()
        return record
    except core_exceptions.ConflictError:
        # The failed flush leaves the session unusable until it is rolled back,
        # and the winner lookup below needs it.
        db.rollback()
        # The pre-check above is read-then-write: a concurrent store of the same
        # bytes for this activity can race it. The unique (activity_id,
        # content_hash) index is what actually guarantees the no-op; losing that
        # race means the other caller stored it, which is the outcome this one
        # wanted too — return the winner rather than surfacing a conflict for
        # what the caller experiences as a successful store.
        winner = activity_media_crud.get_activity_media_by_content_hash(activity_id, content_hash, db)
        # The winner read ends before the storage cleanup, so no transaction stays open across it.
        db.commit()
        _cleanup_orphaned_blob(storage, storage_key, activity_id)
        if winner is None:
            raise
        return winner
    except Exception:
        # Any failure to record the row (a domain error, a failed commit) leaves
        # the blob no row names.
        _cleanup_orphaned_blob(storage, storage_key, activity_id)
        raise


def _to_read_model(
    record: activity_media_contracts.ActivityMediaRecord,
    *,
    with_place: bool = True,
    with_time: bool = True,
) -> activity_media_schema.ActivityMediaRead:
    """Resolve a stored record to the client-facing read model.

    The record→URL step lives here rather than in ``crud`` because addressing a
    blob is a storage/signing concern, not a persistence one — the persistence
    layer has no business knowing that a key becomes a signed route on local disk
    and a presigned URL on S3.

    Args:
        record: The persisted media record.
        with_place: Whether the viewer may know where the photo was taken.
        with_time: Whether the viewer may know when.

    Returns:
        The read model, with the servable URL resolved.
    """
    return activity_media_schema.ActivityMediaRead(
        id=record.id,
        activity_id=record.activity_id,
        media_type=record.media_type,
        url=activity_media_signing.media_url(record.media_path, record.activity_id, record.id),
        latitude=record.latitude if with_place else None,
        longitude=record.longitude if with_place else None,
        taken_at=record.taken_at if with_time else None,
    )


def _list_locked_activity_ids(
    records: Sequence[activity_media_contracts.ActivityMediaRecord], db: Session
) -> set[uuid.UUID]:
    """Return which activities of some records are outside their owner's detail window.

    Args:
        records: The media records, of one or several activities.
        db: Database session.

    Returns:
        The ids of the activities whose photos are served without their position. Only the activities of a record that
        has one are looked up.
    """
    placed = {record.activity_id for record in records if record.latitude is not None}
    return activity_integration.list_locked_activity_ids(placed, db) if placed else set()


def _to_viewer_models(
    records: Sequence[activity_media_contracts.ActivityMediaRecord],
    activity: activity_schema.ActivityRead,
    requester_user_id: uuid.UUID | None,
    *,
    detail_locked: bool,
) -> list[activity_media_schema.ActivityMediaRead]:
    """Resolve an activity's records for one viewer, without what the activity hides from them.

    A photo's position is a point of the route and names the place, so either flag withholds it, and it is locked with
    the route for every viewer, the owner included. Its time is one of the activity, so it goes with the start time.

    Args:
        records: The activity's media records.
        activity: The activity, which does not hide its photos from the viewer.
        requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
        detail_locked: Whether the activity is outside its owner's detail window.

    Returns:
        The read models.
    """

    def hides(flag: str) -> bool:
        return activity_integration.is_hidden_from(activity, requester_user_id, hide_attr=flag)

    with_place = not (detail_locked or hides("hide_map") or hides("hide_location"))
    with_time = not hides("hide_start_time")
    return [_to_read_model(record, with_place=with_place, with_time=with_time) for record in records]


def list_media_for_activities(
    activities: Sequence[activity_schema.ActivityRead],
    requester_user_id: uuid.UUID | None,
    db: Session,
) -> dict[uuid.UUID, list[activity_media_schema.ActivityMediaRead]]:
    """Resolve the media of several activities as one viewer sees it, oldest first, in a constant number of queries.

    Args:
        activities: The activities, which the viewer may read.
        requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
        db: Database session.

    Returns:
        The read models keyed by activity ID; an activity without media, or that hides it from the viewer, has no
        entry.
    """
    shown = {
        activity.id: activity
        for activity in activities
        if not activity_integration.is_hidden_from(activity, requester_user_id, hide_attr=_HIDE_ATTR)
    }
    records = activity_media_crud.get_media_for_visible_activities(list(shown), db)
    locked = _list_locked_activity_ids(records, db)
    by_activity: dict[uuid.UUID, list[activity_media_contracts.ActivityMediaRecord]] = {}
    for record in records:
        by_activity.setdefault(record.activity_id, []).append(record)
    return {
        activity_id: _to_viewer_models(
            media, shown[activity_id], requester_user_id, detail_locked=activity_id in locked
        )
        for activity_id, media in by_activity.items()
    }


def _list_page(
    activity: activity_schema.ActivityRead,
    requester_user_id: uuid.UUID | None,
    db: Session,
    *,
    page_number: int,
    num_records: int,
) -> activity_media_schema.ActivityMediaPage:
    """Return one page of an activity's media for a viewer who may read the activity, empty when it hides its photos."""
    if activity_integration.is_hidden_from(activity, requester_user_id, hide_attr=_HIDE_ATTR):
        return activity_media_schema.ActivityMediaPage.build([], 0, page_number, num_records)
    records = activity_media_crud.get_media_for_activity(
        activity.id, db, page_number=page_number, num_records=num_records
    )
    total = activity_media_crud.count_media_for_activity(activity.id, db)
    detail_locked = activity.id in _list_locked_activity_ids(records, db)
    return activity_media_schema.ActivityMediaPage.build(
        _to_viewer_models(records, activity, requester_user_id, detail_locked=detail_locked),
        total,
        page_number,
        num_records,
    )


def list_activity_media(
    activity_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_CHILD_NUM_RECORDS,
) -> activity_media_schema.ActivityMediaPage:
    """List one page of the media attached to an activity the user may read.

    Args:
        activity_id: The activity whose media to list.
        requester_user_id: The authenticated user.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty when the user may not read the activity, when it hides its photos from
        them or when it has none. The three are deliberately indistinguishable, so the endpoint cannot
        be used to probe which activity ids exist.
    """
    activity = activity_integration.resolve_readable_parent(activity_id, requester_user_id, db)
    if activity is None:
        logger.debug(
            "Listing activity media for an activity the caller may not read; returning empty",
            extra=core_logger.context(activity_id=activity_id, requester_user_id=requester_user_id),
        )
        return activity_media_schema.ActivityMediaPage.build([], 0, page_number, num_records)
    return _list_page(activity, requester_user_id, db, page_number=page_number, num_records=num_records)


def list_public_activity_media(
    activity_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_CHILD_NUM_RECORDS,
) -> activity_media_schema.ActivityMediaPage:
    """List one page of the media of a publicly shared activity for an anonymous viewer.

    Args:
        activity_id: The activity whose media to list.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty when the activity hides its photos or has none.

    Raises:
        NotFoundError: When the activity does not exist or is not publicly shareable, indistinguishable on
            purpose since the route is unauthenticated.
    """
    activity = activity_integration.resolve_public_parent(activity_id, db)
    if activity is None:
        raise core_exceptions.NotFoundError("Activity not found")
    return _list_page(activity, None, db, page_number=page_number, num_records=num_records)


def read_activity_media_blob(
    activity_id: uuid.UUID,
    media_id: uuid.UUID,
    token: str,
    storage: platform_providers.StorageProvider,
    db: Session,
) -> tuple[bytes, str]:
    """Read one media blob for the token-gated serve route.

    Authorization is the signed token the caller presented: it is bound to the
    media id, and the record must also belong to ``activity_id``, so a token
    minted for one activity's photo cannot be replayed under another activity's
    URL.

    Args:
        activity_id: The activity from the request path.
        media_id: The media record from the request path.
        token: The signed access token minted at serialization time.
        storage: The blob-storage provider.
        db: Database session.

    Returns:
        A ``(data, content_type)`` tuple.

    Raises:
        AccessConcealedError: When the token is invalid or forged.
        NotFoundError: When the record does not
            belong to ``activity_id``, or no blob exists. A 404 rather than 403
            avoids confirming the resource to an unauthorized caller.
    """
    if not activity_media_signing.verify_media_token(media_id, token):
        # Security-relevant: either a forged token or one replayed against a
        # different media id. Logged at warning so a probing pattern is visible.
        logger.warning(
            "Rejected an activity media request with an invalid signed token",
            extra=core_logger.context(activity_id=activity_id, media_id=media_id),
        )
        raise core_exceptions.AccessConcealedError("Activity media not found")

    media = activity_media_crud.get_activity_media_by_id(media_id, db)
    if media is None or media.activity_id != activity_id:
        raise core_exceptions.NotFoundError("Activity media not found")

    media_path = media.media_path
    # The lookup read, which holds a pooled connection until the transaction ends; fetching the blob can be
    # slow on object storage.
    db.commit()
    data = storage.get(activity_media_constants.MEDIA_STORAGE_AREA, media_path)
    if data is None:
        logger.warning(
            "Activity media row has no blob behind its storage key",
            extra=core_logger.context(activity_id=activity_id, media_id=media_id),
        )
        raise core_exceptions.NotFoundError("Activity media not found")

    return data, _content_type_for(media_path)


def store_activity_media(
    activity_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    original_filename: str | None,
    read_data: Callable[[], bytes],
    storage: platform_providers.StorageProvider,
    db: Session,
) -> activity_media_schema.ActivityMediaRead:
    """Persist an uploaded image and register it against an activity.

    The activity is checked before ``read_data`` is called, so a request for an activity that is not the
    caller's reads no upload. The bytes ``read_data`` returns are already validated (magic number and size);
    they are written through the storage provider under a server-generated key. If the
    database row cannot be created the blob is removed again, so a failed upload
    leaves nothing behind.

    Args:
        activity_id: The activity to attach the media to.
        requester_user_id: The authenticated user, who must own the activity.
        original_filename: The uploaded filename, used only for its extension.
        read_data: Reads and validates the uploaded image, returning its bytes.
        storage: The blob-storage provider.
        db: Database session.

    Returns:
        The created media record, carrying its signed servable URL, without its position when the activity is outside
        the owner's detail window. The same record is returned, without writing anything new, when the exact same
        bytes are already stored for this activity.

    Raises:
        NotFoundError: When the activity is not the user's.
        DomainError: Whatever ``read_data`` raises when the upload fails validation.
        UnsupportedMediaTypeError: For an unsupported extension.
        QuotaExceededError: When the user's media has reached its quota.
        ConflictError: On a duplicate key.
    """
    _require_owned_activity(activity_id, requester_user_id, db)
    # The ownership read holds a pooled connection until the transaction ends; reading and
    # validating the upload must not keep it.
    db.commit()
    data = read_data()

    created = _persist_media_bytes(activity_id, requester_user_id, original_filename, data, storage, db)

    logger.info(
        "Stored activity media",
        extra=core_logger.context(activity_id=activity_id, requester_user_id=requester_user_id, media_id=created.id),
    )
    return _to_read_model(created, with_place=not _list_locked_activity_ids([created], db))


def store_activity_media_bytes(
    activity_id: uuid.UUID,
    original_filename: str | None,
    data: bytes,
    storage: platform_providers.StorageProvider,
    db: Session,
) -> activity_media_contracts.ActivityMediaRecord:
    """Register already-validated image bytes as media for an activity.

    The server-side ingestion counterpart of :func:`store_activity_media`, for
    bytes that did not arrive as a multipart upload (a Strava bulk export's
    sidecar photos). Callers own the validation — they hold the file, not an
    ``UploadFile`` — but everything after that (the server-generated key, the
    storage area, the row) stays here, so there is one definition of what a
    stored activity media is.

    No ownership check: the caller is a server-side import that just created the
    activity, not a request acting on someone else's data.

    Args:
        activity_id: The activity to attach the media to.
        original_filename: The source filename, used only for its extension.
        data: The validated image bytes.
        storage: The blob-storage provider.
        db: Database session.

    Returns:
        The stored record — freshly created, or the existing one when a
        bulk-import re-run hands back a photo already stored for this activity.

    Raises:
        NotFoundError: When the activity does not exist.
        UnsupportedMediaTypeError: For an unsupported extension.
        QuotaExceededError: When the owner's media has reached its quota.
    """
    activity = activity_integration.get_activity(activity_id, db)
    if activity is None or activity.user_id is None:
        raise core_exceptions.NotFoundError("Activity not found")
    created = _persist_media_bytes(activity_id, activity.user_id, original_filename, data, storage, db)
    logger.debug(
        "Stored activity media from a server-side import",
        extra=core_logger.context(activity_id=activity_id, media_id=created.id),
    )
    return created


def delete_activity_media(
    activity_id: uuid.UUID,
    media_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
    db: Session,
) -> None:
    """Delete one of the user's media records and its stored blob.

    Args:
        activity_id: The activity the media must belong to, taken from the route
            path. Checked so a media id cannot be deleted through an unrelated
            activity's URL.
        media_id: The media record to delete.
        requester_user_id: The authenticated user, who must own the owning activity.
        storage: The blob-storage provider.
        db: Database session.

    Raises:
        NotFoundError: When ``activity_id`` is not the user's, or the media does
            not exist or does not belong to it. Ownership is checked first, so
            another user gets the same answer whether or not the media exists.
    """
    _require_owned_activity(activity_id, requester_user_id, db)

    media = activity_media_crud.get_activity_media_by_id(media_id, db)
    if media is None or media.activity_id != activity_id:
        raise core_exceptions.NotFoundError("Activity media not found")

    activity_media_crud.delete_activity_media(media_id, db)
    activity_integration.touch_activity(activity_id, db)
    db.commit()

    if media.media_path:
        # Best-effort: the row is the source of truth, and a stray blob is
        # harmless because nothing serves it without a signed token.
        try:
            storage.delete(activity_media_constants.MEDIA_STORAGE_AREA, media.media_path)
        except platform_providers.StorageBackendUnavailableError as storage_err:
            logger.warning(
                "Failed to remove the stored blob for a deleted activity media record",
                exc_info=storage_err,
                extra=core_logger.context(media_id=media_id),
            )

    logger.info(
        "Deleted activity media",
        extra=core_logger.context(activity_id=activity_id, media_id=media_id, requester_user_id=requester_user_id),
    )


def delete_media_files_for_activity(activity_id: uuid.UUID, storage: platform_providers.StorageProvider) -> int:
    """Remove every stored media blob belonging to one activity.

    Used by the ``activity.deleted`` cleanup subscriber. It works from the
    activity id alone and never touches the database, which is the only thing
    that *can* work here: ``activity_media`` rows are ``ON DELETE CASCADE``, so by
    the time the event is handled the rows carrying the storage key are already
    gone. Keys are ``{activity_id}_{uuid}{ext}``, so the id is enough to list them
    back off the provider.

    Idempotent, and safe to run for an activity that never had media. A storage
    failure propagates so the durable runner retries the remaining blobs.

    Args:
        activity_id: The deleted activity whose media blobs to remove.
        storage: The blob-storage provider.

    Returns:
        The number of blobs removed.

    Raises:
        StorageBackendUnavailableError: When the backend cannot list or delete.
    """
    removed = 0
    for key in storage.list_keys(activity_media_constants.MEDIA_STORAGE_AREA, _key_prefix(activity_id)):
        storage.delete(activity_media_constants.MEDIA_STORAGE_AREA, key)
        removed += 1

    if removed:
        logger.info(
            "Removed media blobs for a deleted activity",
            extra=core_logger.context(activity_id=activity_id, removed=removed),
        )
    return removed


def list_media_blobs(activity_id: uuid.UUID, storage: platform_providers.StorageProvider) -> list[tuple[str, bytes]]:
    """Return every readable media blob attached to an activity.

    Best-effort per blob for the profile export: a blob that cannot be read is
    skipped, so one bad object never aborts the whole export. A failure listing
    the keys propagates; the export caller skips that activity's media.

    Args:
        activity_id: The activity whose blobs to read.
        storage: The blob-storage provider.

    Returns:
        ``(storage_key, bytes)`` pairs for the blobs that could be read.

    Raises:
        StorageBackendUnavailableError: When the backend cannot list the keys.
    """
    keys = storage.list_keys(activity_media_constants.MEDIA_STORAGE_AREA, _key_prefix(activity_id))

    blobs: list[tuple[str, bytes]] = []
    for key in keys:
        try:
            data = storage.get(activity_media_constants.MEDIA_STORAGE_AREA, key)
        except platform_providers.StorageBackendUnavailableError as err:
            logger.warning(
                "Could not read a media blob; skipping it",
                exc_info=err,
                extra=core_logger.context(storage_key=key),
            )
            continue
        if data is None:
            logger.warning("Media blob is missing behind its key", extra=core_logger.context(storage_key=key))
            continue
        blobs.append((key, data))
    return blobs


def restore_media_blob(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    file_name: str,
    data: bytes,
    storage: platform_providers.StorageProvider,
) -> bool:
    """Store one media file of a profile archive for the restored record that names it, within the owner's quota.

    The records are restored and committed before the files are read, so a file the quota leaves out takes its record
    with it. No session is open while the file is written.

    Args:
        activity_id: The restored activity the file belongs to.
        user_id: The activity's owner, whose quota applies.
        file_name: The exported file name after the activity id, with its extension.
        data: The already-validated image bytes.
        storage: The blob-storage provider.

    Returns:
        Whether the file was stored; False when no media record names it.

    Raises:
        QuotaExceededError: When the owner's media has reached its quota; the file's record is deleted.
    """
    key = media_key(activity_id, file_name)
    with core_database.SessionLocal() as db:
        if not activity_media_crud.has_media_path(key, db):
            logger.warning(
                "Left out an archived media file that no media record names",
                extra=core_logger.context(activity_id=activity_id),
            )
            return False
        if _is_quota_reached(user_id, db):
            activity_media_crud.delete_media_by_path(key, db)
            db.commit()
            logger.warning(
                "Left out an archived media file and its record: the account has reached its quota",
                extra=core_logger.context(activity_id=activity_id, user_id=user_id),
            )
            raise core_exceptions.QuotaExceededError
    storage.save(activity_media_constants.MEDIA_STORAGE_AREA, key, data)
    with core_database.SessionLocal() as db:
        activity_media_crud.set_missing_media_size(key, len(data), db)
        db.commit()
    logger.debug("Restored an archived media file", extra=core_logger.context(activity_id=activity_id))
    return True


def rekey_media_path(old_key: str, archived_activity_id: uuid.UUID, new_activity_id: uuid.UUID) -> str | None:
    """Return an exported media key re-addressed to a restored activity.

    Args:
        old_key: The ``media_path`` recorded in a profile archive.
        archived_activity_id: The id of the activity the record was exported under.
        new_activity_id: The activity the record is being restored onto.

    Returns:
        The key under the new activity, or ``None`` when ``old_key`` is not a
        flat ``{archived_activity_id}_{suffix}`` key (the archive is untrusted).
    """
    suffix = old_key.removeprefix(f"{archived_activity_id}_")
    if suffix == old_key or _FLAT_SUFFIX_PATTERN.fullmatch(suffix) is None:
        return None
    return media_key(new_activity_id, suffix)


def _activity_id_of_media_key(key: str) -> uuid.UUID | None:
    """Return the activity id a flat ``{activity_id}_{suffix}`` media key names.

    Args:
        key: A storage key in the media area.

    Returns:
        The activity id, or ``None`` when the key does not match the layout.
    """
    match = _MEDIA_KEY_PATTERN.fullmatch(key)
    return uuid.UUID(match.group("activity_id")) if match else None


def sweep_orphaned_media(storage: platform_providers.StorageProvider) -> int:
    """Delete media blobs that no longer belong to anything.

    The storage-side net for the cleanup paths. A blob is swept when its activity
    is gone (a dropped ``activity.deleted`` event, since the media rows cascade
    with the activity) or when no media row names it (a failed best-effort delete
    after the row was removed). Only a scan of the area finds either. The lookups
    run in their own short sessions, so none is open during a storage call.

    Args:
        storage: The blob-storage provider.

    Returns:
        The number of blobs deleted.
    """
    removed = core_blob_sweep.sweep_orphaned_blobs(
        storage,
        activity_media_constants.MEDIA_STORAGE_AREA,
        activity_integration.filter_existing_activity_ids,
        _activity_id_of_media_key,
    )
    return removed + core_blob_sweep.sweep_unreferenced_blobs(
        storage,
        activity_media_constants.MEDIA_STORAGE_AREA,
        activity_media_crud.get_existing_media_paths,
    )
