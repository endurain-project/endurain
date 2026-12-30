"""Persistence for activity media records.

Pure persistence: ownership checks, upload handling and blob cleanup live in
``service.py``, so this module never reaches into another subpackage's CRUD and
never touches storage. It returns the internal
:class:`~modules.activities.activity_media.contracts.ActivityMediaRecord`, which
carries the storage key; turning that key into a servable URL is an addressing
concern owned by ``service.py``, not by the persistence layer.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, Select, func, select, update
from sqlalchemy import delete as sa_delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.pagination as core_pagination
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_media.contracts as activity_media_contracts
import modules.activities.activity_media.models as activity_media_models
import modules.activities.activity_media.serializers as activity_media_serializers

#: The gap between the creation times of the photos of one batch, so they sort in the order they were given.
_PHOTO_SPACING = timedelta(microseconds=1)


def get_all_activity_media(
    db: Session,
) -> list[activity_media_contracts.ActivityMediaRecord]:
    """Retrieve every activity media record in the database.

    Args:
        db: Database session.

    Returns:
        The media records (empty if none exist).
    """
    stmt = select(activity_media_models.ActivityMedia)
    return [activity_media_serializers.to_read_schema(media) for media in db.scalars(stmt).all()]


def replace_activity_media_paths(changes: Sequence[tuple[uuid.UUID, str, str]], db: Session) -> None:
    """Stage new storage keys, each only where the media record still holds the key it was read with.

    The caller commits.

    Args:
        changes: ``(media id, current media_path, new media_path)`` triples.
        db: Database session.
    """
    for media_id, old_path, new_path in changes:
        db.execute(
            update(activity_media_models.ActivityMedia)
            .where(
                activity_media_models.ActivityMedia.id == media_id,
                activity_media_models.ActivityMedia.media_path == old_path,
            )
            .values(media_path=new_path)
        )
    db.flush()


def get_activity_media_by_id(
    activity_media_id: uuid.UUID,
    db: Session,
) -> activity_media_contracts.ActivityMediaRecord | None:
    """Retrieve a single media record by id, without any permission check.

    Args:
        activity_media_id: The media record to fetch.
        db: Database session.

    Returns:
        The media record, or None when no such record exists.
    """
    stmt = select(activity_media_models.ActivityMedia).where(
        activity_media_models.ActivityMedia.id == activity_media_id
    )
    media = db.scalars(stmt).first()
    return activity_media_serializers.to_read_schema(media) if media is not None else None


def get_media_for_activity(
    activity_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = 200,
) -> list[activity_media_contracts.ActivityMediaRecord]:
    """Retrieve one page of a single activity's media records, oldest first.

    Permission is the caller's concern; see
    :func:`modules.activities.activity_media.service.list_activity_media`.

    Args:
        activity_id: Activity ID to fetch media for.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page of media records (empty when the activity has none).
    """
    stmt = (
        _media_for_activity_query(activity_id)
        .offset(core_pagination.page_offset(page_number, num_records))
        .limit(num_records)
    )
    return [activity_media_serializers.to_read_schema(media) for media in db.scalars(stmt).all()]


def _media_for_activity_query(activity_id: uuid.UUID) -> Select[activity_media_models.ActivityMedia]:
    return (
        select(activity_media_models.ActivityMedia)
        .where(activity_media_models.ActivityMedia.activity_id == activity_id)
        .order_by(activity_media_models.ActivityMedia.created_at, activity_media_models.ActivityMedia.id)
    )


def count_media_for_activity(activity_id: uuid.UUID, db: Session) -> int:
    """Count an activity's media records.

    Args:
        activity_id: Activity ID to count media for.
        db: Database session.

    Returns:
        The total number of media records.
    """
    stmt = select(func.count()).where(activity_media_models.ActivityMedia.activity_id == activity_id)
    return db.scalar(stmt) or 0


def get_activities_media(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> list[activity_media_contracts.ActivityMediaRecord]:
    """Retrieve the media records of several activities at once.

    Performs no access check and joins no parent row: which activities the
    caller may read is decided before this is reached, by the activities
    integration service that owns them.

    Args:
        activity_ids: The activities to read, already scoped to the caller.
        db: Database session.

    Returns:
        The media records of those activities, empty when there are none.
    """
    if not activity_ids:
        return []

    stmt = (
        select(activity_media_models.ActivityMedia)
        .where(activity_media_models.ActivityMedia.activity_id.in_(activity_ids))
        .order_by(activity_media_models.ActivityMedia.created_at, activity_media_models.ActivityMedia.id)
    )
    return [activity_media_serializers.to_read_schema(media) for media in db.scalars(stmt).all()]


def get_media_for_visible_activities(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> list[activity_media_contracts.ActivityMediaRecord]:
    """Retrieve the media records of several activities a viewer may see the photos of, oldest first, in one query.

    Performs no access check: the media service passes only IDs of activities that do not hide
    their photos from the viewer, which is the rule :func:`get_media_for_activity` leaves to its caller.

    Args:
        activity_ids: The activities to read, already scoped to the viewer.
        db: Database session.

    Returns:
        The media records of those activities, empty when there are none.
    """
    if not activity_ids:
        return []

    stmt = (
        select(activity_media_models.ActivityMedia)
        .where(activity_media_models.ActivityMedia.activity_id.in_(activity_ids))
        .order_by(activity_media_models.ActivityMedia.created_at, activity_media_models.ActivityMedia.id)
    )
    return [activity_media_serializers.to_read_schema(media) for media in db.scalars(stmt).all()]


def get_existing_media_paths(media_paths: list[str], db: Session) -> set[str]:
    """Return which of the given storage keys a row still names.

    A blob a WebP copy replaced is named until the conversion deletes it, so a reader that looked up its key still
    finds it.

    Args:
        media_paths: Storage keys to look up.
        db: Database session.

    Returns:
        The subset of ``media_paths`` held by a media record or recorded as replaced.
    """
    if not media_paths:
        return set()
    stmt = (
        select(activity_media_models.ActivityMedia.media_path)
        .where(activity_media_models.ActivityMedia.media_path.in_(media_paths))
        .union(
            select(activity_media_models.ActivityMediaReplacedBlob.storage_key).where(
                activity_media_models.ActivityMediaReplacedBlob.storage_key.in_(media_paths)
            )
        )
    )
    return {path for path in db.scalars(stmt).all() if path is not None}


def _due_for_webp() -> tuple[ColumnElement[bool], ...]:
    """Return the conditions a photo to convert to WebP meets: another format, and not found unable to convert."""
    return (
        func.lower(activity_media_models.ActivityMedia.media_path).not_like("%.webp"),
        activity_media_models.ActivityMedia.webp_unsupported.is_(False),
    )


def has_media_due_for_webp(db: Session) -> bool:
    """Return whether any photo is to be converted to WebP.

    Args:
        db: Database session.

    Returns:
        True when at least one is.
    """
    return db.scalar(select(select(activity_media_models.ActivityMedia.id).where(*_due_for_webp()).exists())) or False


def list_media_due_for_webp(
    after: uuid.UUID | None, limit: int, db: Session
) -> list[activity_media_contracts.ActivityMediaRecord]:
    """List the photos to convert to WebP, in id order, after a position.

    Args:
        after: The last id of the previous page, or ``None`` for the first page.
        limit: The most records to return.
        db: Database session.

    Returns:
        The media records.
    """
    stmt = select(activity_media_models.ActivityMedia).where(*_due_for_webp())
    if after is not None:
        stmt = stmt.where(activity_media_models.ActivityMedia.id > after)
    stmt = stmt.order_by(activity_media_models.ActivityMedia.id).limit(limit)
    return [activity_media_serializers.to_read_schema(media) for media in db.scalars(stmt).all()]


def mark_webp_unsupported(media_id: uuid.UUID, db: Session) -> None:
    """Stage the mark of a photo that cannot be converted to WebP, so it is not tried again.

    Args:
        media_id: The media record.
        db: Database session.
    """
    db.execute(
        update(activity_media_models.ActivityMedia)
        .where(activity_media_models.ActivityMedia.id == media_id)
        .values(webp_unsupported=True)
    )
    db.flush()


def replace_media_blob(
    media_id: uuid.UUID, old_path: str, new_path: str, size_bytes: int, replaced_at: datetime, db: Session
) -> bool:
    """Stage a new storage key and size for a media record and the record of the blob it replaces.

    Args:
        media_id: The media record.
        old_path: The key the record was read with.
        new_path: The key of the blob that replaces it.
        size_bytes: Bytes of the blob that replaces it.
        replaced_at: When the new blob replaces the old one.
        db: Database session.

    Returns:
        True when the record was repointed; False when it is gone or no longer holds ``old_path``, and nothing changed.
    """
    repointed = db.scalar(
        update(activity_media_models.ActivityMedia)
        .where(
            activity_media_models.ActivityMedia.id == media_id,
            activity_media_models.ActivityMedia.media_path == old_path,
        )
        .values(media_path=new_path, size_bytes=size_bytes)
        .returning(activity_media_models.ActivityMedia.id)
    )
    if repointed is None:
        return False
    db.add(activity_media_models.ActivityMediaReplacedBlob(storage_key=old_path, replaced_at=replaced_at))
    db.flush()
    return True


def sum_media_size(activity_ids: Select[uuid.UUID], db: Session) -> int:
    """Add up the size of the media of the activities a query selects.

    Args:
        activity_ids: Selects the activities' ids.
        db: Database session.

    Returns:
        The bytes; a media record without a size counts as 0.
    """
    media = activity_media_models.ActivityMedia
    # Postgres sums a bigint column as numeric.
    return int(db.scalar(select(func.sum(media.size_bytes)).where(media.activity_id.in_(activity_ids))) or 0)


def _without_size_after(after: uuid.UUID | None) -> tuple[ColumnElement[bool], ...]:
    """Return the conditions a media record with a blob but no size meets, after a position in id order."""
    media = activity_media_models.ActivityMedia
    conditions = (media.size_bytes.is_(None), media.media_path.is_not(None))
    return conditions if after is None else (*conditions, media.id > after)


def count_media_without_size_after(after: uuid.UUID | None, db: Session) -> int:
    """Count the media records with a blob but no size, after a position in id order.

    Args:
        after: Count the records after this id; ``None`` from the first.
        db: Database session.

    Returns:
        The number of such records.
    """
    media = activity_media_models.ActivityMedia
    return db.scalar(select(func.count()).select_from(media).where(*_without_size_after(after))) or 0


def list_media_without_size_after(
    after: uuid.UUID | None, limit: int, db: Session
) -> list[activity_media_contracts.ActivityMediaRecord]:
    """List the media records with a blob but no size, in id order after a position.

    Args:
        after: List the records after this id; ``None`` from the first.
        limit: The most records to return.
        db: Database session.

    Returns:
        The media records.
    """
    media = activity_media_models.ActivityMedia
    stmt = select(media).where(*_without_size_after(after)).order_by(media.id).limit(limit)
    return [activity_media_serializers.to_read_schema(row) for row in db.scalars(stmt).all()]


def set_missing_media_size(media_path: str, size_bytes: int, db: Session) -> bool:
    """Stage the size of the media record that holds a storage key, unless it has one.

    Args:
        media_path: The key of the blob the size was read from; keys are unique.
        size_bytes: Bytes of the blob.
        db: Database session.

    Returns:
        Whether the size was set; False when no record holds the key any more, or the one that does has a size.
    """
    media = activity_media_models.ActivityMedia
    updated = db.scalar(
        update(media)
        .where(media.media_path == media_path, media.size_bytes.is_(None))
        .values(size_bytes=size_bytes)
        .returning(media.id)
    )
    db.flush()
    return updated is not None


def has_media_path(media_path: str, db: Session) -> bool:
    """Return whether a media record holds a storage key.

    Args:
        media_path: The key to look up.
        db: Database session.

    Returns:
        True when one does.
    """
    media = activity_media_models.ActivityMedia
    return db.scalar(select(media.id).where(media.media_path == media_path)) is not None


def delete_media_by_path(media_path: str, db: Session) -> None:
    """Stage the deletion of the media record that holds a storage key.

    Args:
        media_path: The key; nothing is deleted when no record holds it.
        db: Database session.
    """
    media = activity_media_models.ActivityMedia
    db.execute(sa_delete(media).where(media.media_path == media_path))
    db.flush()


def list_replaced_before(before: datetime, limit: int, db: Session) -> list[str]:
    """Return the keys of the blobs replaced at or before a time, oldest first.

    Args:
        before: The latest ``replaced_at`` to list.
        limit: The most keys to return.
        db: Database session.

    Returns:
        Up to ``limit`` keys, ordered by ``replaced_at`` and then key.
    """
    replaced = activity_media_models.ActivityMediaReplacedBlob
    return list(
        db.scalars(
            select(replaced.storage_key)
            .where(replaced.replaced_at <= before)
            .order_by(replaced.replaced_at, replaced.storage_key)
            .limit(limit)
        )
    )


def delete_replaced_blobs(keys: Sequence[str], db: Session) -> None:
    """Stage the removal of the records of replaced blobs.

    Args:
        keys: The blobs' keys.
        db: Database session.
    """
    if not keys:
        return
    replaced = activity_media_models.ActivityMediaReplacedBlob
    db.execute(sa_delete(replaced).where(replaced.storage_key.in_(keys)))
    db.flush()


def get_activity_media_by_content_hash(
    activity_id: uuid.UUID,
    content_hash: str,
    db: Session,
) -> activity_media_contracts.ActivityMediaRecord | None:
    """Get an activity's media record by the content hash of its bytes.

    Used to make re-storing the same photo for an activity a no-op — a retried
    upload, or a Strava bulk-export re-run — the media counterpart of
    the unique source indexes of an activity.

    Args:
        activity_id: The activity the media must belong to.
        content_hash: SHA-256 of the media bytes.
        db: Database session.

    Returns:
        The matching media record, or None when there isn't one.
    """
    stmt = select(activity_media_models.ActivityMedia).where(
        activity_media_models.ActivityMedia.activity_id == activity_id,
        activity_media_models.ActivityMedia.content_hash == content_hash,
    )
    media = db.scalars(stmt).first()
    return activity_media_serializers.to_read_schema(media) if media is not None else None


def create_activity_media(
    activity_id: uuid.UUID,
    media_key: str,
    db: Session,
    *,
    content_hash: str | None = None,
    size_bytes: int | None = None,
    capture: activity_media_contracts.ActivityMediaCapture | None = None,
) -> activity_media_contracts.ActivityMediaRecord:
    """Stage a new activity media record (flushed, not committed).

    Args:
        activity_id: Activity ID the media belongs to.
        media_key: ``StorageProvider`` key the blob was saved under.
        db: Database session.
        content_hash: SHA-256 of the media bytes, when known. Persisted so a
            later store of the same photo for this activity can be recognised
            as a duplicate instead of creating a second row.
        size_bytes: Bytes of the blob as stored, when known.
        capture: Where and when the photo was taken, when known.

    Returns:
        The newly created media record.

    Raises:
        ConflictError: If a record with the same ``media_path`` exists, or the
            same ``content_hash`` is already stored for this activity.
    """
    try:
        db_activity_media = activity_media_models.ActivityMedia(
            activity_id=activity_id,
            media_path=media_key,
            media_type=activity_constants.MediaType.PHOTO.stored,
            content_hash=content_hash,
            size_bytes=size_bytes,
            created_at=datetime.now(UTC),
            **(capture.model_dump() if capture is not None else {}),
        )
        db.add(db_activity_media)
        db.flush()
        db.refresh(db_activity_media)
        return activity_media_serializers.to_read_schema(db_activity_media)
    except IntegrityError as integrity_error:
        raise core_exceptions.ConflictError(
            "Duplicate entry error. Check if path/file name or content are unique."
        ) from integrity_error


def set_media_capture(media_id: uuid.UUID, capture: activity_media_contracts.ActivityMediaCapture, db: Session) -> None:
    """Stage where and when a stored photo was taken.

    Args:
        media_id: The media record.
        capture: The place and the time.
        db: Database session.
    """
    db.execute(
        update(activity_media_models.ActivityMedia)
        .where(activity_media_models.ActivityMedia.id == media_id)
        .values(**capture.model_dump())
    )
    db.flush()


def create_activity_medias(
    activity_media: list[activity_media_contracts.ActivityMediaCreate],
    activity_id: uuid.UUID,
    db: Session,
) -> None:
    """Stage a batch of activity media records for a single activity.

    Args:
        activity_media: The media records to persist.
        activity_id: Activity ID the media belong to.
        db: Database session.
    """
    media: list[activity_media_models.ActivityMedia] = []
    created_at = datetime.now(UTC)
    for position, media_item in enumerate(activity_media):
        media.append(
            activity_media_models.ActivityMedia(
                activity_id=activity_id,
                media_path=media_item.media_path,
                media_type=media_item.media_type.stored,
                content_hash=media_item.content_hash,
                latitude=media_item.latitude,
                longitude=media_item.longitude,
                taken_at=media_item.taken_at,
                created_at=created_at + position * _PHOTO_SPACING,
            )
        )

    if not media:
        return

    db.add_all(media)
    db.flush()


def delete_activity_media(activity_media_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of an activity media record.

    Permission and file cleanup are the caller's concern; see
    :func:`modules.activities.activity_media.service.delete_activity_media`.

    Args:
        activity_media_id: ID of the activity media record to delete.
        db: Database session.

    Raises:
        NotFoundError: If the media record does not exist.
    """
    stmt = select(activity_media_models.ActivityMedia).where(
        activity_media_models.ActivityMedia.id == activity_media_id
    )
    activity_media = db.scalars(stmt).first()

    if not activity_media:
        raise core_exceptions.NotFoundError("Activity media not found")

    db.delete(activity_media)
    db.flush()
