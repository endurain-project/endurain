"""Public record and blob operations for activity media."""

import re
import uuid
from collections.abc import Sequence
from typing import Any

import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
from sqlalchemy.orm import Session

import core.logger as core_logger
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_media.contracts as activity_media_contracts
import modules.activities.activity_media.crud as activity_media_crud
import modules.activities.activity_media.schema as activity_media_schema
import modules.activities.activity_media.service as activity_media_service
import modules.activities.contributors as activities_contributors
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)

_HASH_PATTERN = re.compile(activity_media_contracts.CONTENT_HASH_PATTERN)


def _list_media_for_activities(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> list[activity_media_contracts.ActivityMediaRecord]:
    """Return media records for activity IDs already scoped by the caller.

    Args:
        activity_ids: IDs of the activities to read.
        db: Database session.

    Returns:
        Media records for activity IDs already scoped by the caller.
    """
    return activity_media_crud.get_activities_media(activity_ids, db)


def _restore_media_records(
    media: list[activity_media_contracts.ActivityMediaCreate],
    activity_id: uuid.UUID,
    db: Session,
) -> None:
    """Restore media records for one activity.

    Args:
        media: Media records to restore.
        activity_id: ID of the parent activity.
        db: Database session.
    """
    activity_media_crud.create_activity_medias(media, activity_id, db)


def _restore_profile_records(
    records: list[dict[str, Any]],
    original_activity_id: uuid.UUID,
    new_activity: activity_schema.ActivityRead,
    db: Session,
) -> int:
    """Validate and restore profile media records for one activity.

    Args:
        records: Profile records to restore.
        original_activity_id: The activity id the records were exported under.
        new_activity: The activity the records are restored onto.
        db: Database session.

    Returns:
        The number of records restored.
    """
    media: list[activity_media_contracts.ActivityMediaCreate] = []
    seen_hashes: set[str] = set()
    for record in records:
        if users_profile_contracts.archived_id(record.get("activity_id")) != original_activity_id:
            continue
        data = dict(record)
        old_key = data.get("media_path")
        if not old_key:
            continue
        media_path = activity_media_service.rekey_media_path(str(old_key), original_activity_id, new_activity.id)
        if media_path is None:
            logger.warning(
                "Skipping activity media with invalid key",
                extra=core_logger.context(media_path=old_key),
            )
            continue
        content_hash = data.get("content_hash")
        if content_hash is not None and not (isinstance(content_hash, str) and _HASH_PATTERN.fullmatch(content_hash)):
            logger.warning(
                "Restoring activity media without its invalid content hash",
                extra=core_logger.context(media_path=old_key),
            )
            content_hash = None
        if content_hash is not None:
            if content_hash in seen_hashes:
                logger.warning(
                    "Skipping activity media with a duplicate content hash",
                    extra=core_logger.context(media_path=old_key),
                )
                continue
            seen_hashes.add(content_hash)
        media.append(
            activity_media_contracts.ActivityMediaCreate(
                media_path=media_path,
                media_type=data.get("media_type", activity_constants.MediaType.PHOTO),
                content_hash=content_hash,
                latitude=data.get("latitude"),
                longitude=data.get("longitude"),
                taken_at=data.get("taken_at"),
            )
        )

    if media:
        _restore_media_records(media, new_activity.id, db)
    return len(media)


def profile_contributor() -> activities_contributors.ProfileActivityContributor:
    """Return the activity-media profile contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.ProfileActivityContributor(
        key="media",
        archive_path="data/activity_media.json",
        count_key="activity_media",
        split=False,
        export=_list_media_for_activities,
        restore=_restore_profile_records,
    )


def media_for_activities(
    activities: Sequence[activity_schema.ActivityRead],
    requester_user_id: uuid.UUID | None,
    db: Session,
) -> dict[uuid.UUID, list[activity_media_schema.ActivityMediaRead]]:
    """Return the media of several activities, as the per-activity endpoint returns it.

    Args:
        activities: The activities, which the requester may read.
        requester_user_id: The authenticated caller, or ``None`` for an anonymous viewer.
        db: Database session.

    Returns:
        The signed read models keyed by activity ID; an activity without media the requester may see has no entry.
    """
    return activity_media_service.list_media_for_activities(activities, requester_user_id, db)


def attach_media_bytes(
    activity_id: uuid.UUID,
    original_filename: str | None,
    data: bytes,
    db: Session,
) -> activity_media_contracts.ActivityMediaRecord:
    """Attach already-validated image bytes to an activity.

    A server-side import calls this with no request to carry the provider, so
    this surface function is the point that resolves it.

    Args:
        activity_id: ID of the activity.
        original_filename: The client's original filename, or None.
        data: The parsed component payload.
        db: Database session.

    Returns:
        The stored media record.
    """
    storage = platform_runtime.get_active_platform().storage
    return activity_media_service.store_activity_media_bytes(activity_id, original_filename, data, storage, db)


def list_media_blobs(
    activity_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
) -> list[tuple[str, bytes]]:
    """Return every readable media blob attached to an activity.

    Args:
        activity_id: ID of the activity.
        storage: The blob-storage provider.

    Returns:
        Every readable media blob attached to an activity.
    """
    return activity_media_service.list_media_blobs(activity_id, storage)


def get_used_bytes(user_id: uuid.UUID, db: Session) -> int:
    """Return how many bytes the media of a user's activities takes.

    Args:
        user_id: The user.
        db: Database session.

    Returns:
        The bytes; media whose size is not known counts as 0.
    """
    return activity_media_service.get_used_bytes(user_id, db)


def restore_media_blob(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    file_name: str,
    data: bytes,
    storage: platform_providers.StorageProvider,
) -> bool:
    """Store one media file of a profile archive for the restored record that names it, within the owner's quota.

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
    return activity_media_service.restore_media_blob(activity_id, user_id, file_name, data, storage)
