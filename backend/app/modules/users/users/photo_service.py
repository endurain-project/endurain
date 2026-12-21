"""Profile photo storage for users.

The photo itself lives in the platform ``StorageProvider``; the user row holds only its key.
"""

import os
import uuid
from collections.abc import Callable

import jasil.audit as jasil_audit
import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.blob_sweep as core_blob_sweep
import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import core.logger as core_logger
import modules.users.users.audit_actions as users_audit_actions
import modules.users.users.constants as users_constants
import modules.users.users.crud as users_crud
import modules.users.users.signing as users_signing

logger = core_logger.get_logger(__name__)


def delete_photo_files(user_id: uuid.UUID, storage: platform_providers.StorageProvider) -> None:
    """Delete every stored photo blob of a user.

    Part of erasing an account, so a storage failure is raised: the deletion is retried rather than
    reported complete with the photo left behind.

    Args:
        user_id: ID of the user whose photo files to delete.
        storage: The platform storage provider.
    """
    for key in storage.list_keys(users_constants.USER_IMAGE_STORAGE_AREA, f"{user_id}."):
        storage.delete(users_constants.USER_IMAGE_STORAGE_AREA, key)


def sweep_unreferenced_photos(storage: platform_providers.StorageProvider) -> int:
    """Delete photo blobs no user names any more.

    The reconciliation net of the photo area: it removes what a failed best-effort delete left after
    a photo was replaced or removed, and an upload whose key was never recorded.

    Args:
        storage: The platform storage provider.

    Returns:
        The number of blobs deleted.
    """
    removed = core_blob_sweep.sweep_unreferenced_blobs(
        storage, users_constants.USER_IMAGE_STORAGE_AREA, _referenced_photo_keys
    )
    if removed:
        logger.info("Removed user photos no user names", extra=core_logger.context(removed=removed))
    return removed


def _referenced_photo_keys(keys: list[str], db: Session) -> set[str]:
    """Tell which of the given photo-area keys must be kept.

    A key is ``{user_id}{extension}``. It is kept while its user's row names it. A key that names no user
    is not this area's to judge and is kept too.

    Args:
        keys: Keys found in the photo area.
        db: Database session.

    Returns:
        The keys to keep.
    """
    owners = {key: _owner_of(key) for key in keys}
    named = users_crud.get_photo_keys_by_user_ids(sorted({owner for owner in owners.values() if owner is not None}), db)
    return {key for key, owner in owners.items() if owner is None or named.get(owner) == key}


def _owner_of(key: str) -> uuid.UUID | None:
    """Return the user a photo key belongs to, or None for a key that names no user.

    Args:
        key: A key in the photo area.

    Returns:
        The user id, or None.
    """
    stem = os.path.splitext(key)[0]
    try:
        owner = uuid.UUID(stem)
    except ValueError:
        return None
    return owner if str(owner) == stem else None


def _delete_replaced_blob(
    user_id: uuid.UUID, replaced: str | None, keep: str | None, storage: platform_providers.StorageProvider
) -> None:
    """Delete the blob a committed change replaced, as housekeeping.

    Only the key the row held is removed, never a listing of the user's blobs: a listing could
    include the blob of a concurrent upload that has not committed yet. Failing to remove it only
    wastes space, and the photo sweep removes what no user names, so the failure is logged and not
    raised.

    Args:
        user_id: The user whose old blob to remove.
        replaced: The key the row held before the change.
        keep: The key the row holds now, which must stay.
        storage: The platform storage provider.
    """
    if replaced is None or replaced == keep:
        return
    try:
        storage.delete(users_constants.USER_IMAGE_STORAGE_AREA, replaced)
    except platform_providers.StorageBackendUnavailableError as err:
        logger.warning(
            "Could not remove a replaced user photo", exc_info=err, extra=core_logger.context(user_id=user_id)
        )


def _stage_photo_audit(user_id: uuid.UUID, db: Session) -> None:
    """Stage ``users.user.update`` for an administrator's photo change, in the transaction that commits it.

    Args:
        user_id: The user whose photo changed.
        db: Database session.
    """
    jasil_audit.stage(
        db,
        users_audit_actions.USER_UPDATE,
        target_type="user",
        target_id=str(user_id),
        target_owner_id=str(user_id),
        details=users_audit_actions.UserUpdateDetails(changed_fields=["photo_path"]),
    )


def delete_photo(
    user_id: uuid.UUID, storage: platform_providers.StorageProvider, db: Session, *, audit: bool = False
) -> None:
    """Clear a user's photo reference, commit, then delete the stored blob.

    The reference is committed first, so a failure never leaves a row pointing at a blob that
    is already gone.

    Args:
        user_id: ID of the user whose photo to delete.
        storage: The platform storage provider.
        db: Database session.
        audit: Record ``users.user.update`` when a photo was cleared; set by the administrator's route, since
            a user's own photo is a personal record.

    Raises:
        NotFoundError: If the user does not exist.
    """
    replaced = users_crud.replace_photo_key(user_id, None, db)
    if audit and replaced is not None:
        _stage_photo_audit(user_id, db)
    db.commit()
    logger.debug("User photo removed", extra=core_logger.context(user_id=user_id))

    _delete_replaced_blob(user_id, replaced, None, storage)


def store_photo(
    user_id: uuid.UUID,
    extension: str,
    data: bytes,
    storage: platform_providers.StorageProvider,
    db: Session,
    *,
    audit: bool = False,
) -> str:
    """Store a user's already validated photo as a square WebP, record its key and commit.

    Args:
        user_id: ID of the user whose photo is being saved.
        extension: The uploaded image's extension including the dot; only an allowed photo extension is accepted.
        data: The validated image bytes.
        storage: The platform storage provider.
        db: Database session.
        audit: Record ``users.user.update``; set by the administrator's route.

    Returns:
        The storage key of the saved photo, always ``{user_id}.webp``.
    """
    return _store_photo(user_id, extension, lambda: data, storage, db, audit=audit)[0]


def _store_photo(
    user_id: uuid.UUID,
    extension: str,
    read_data: Callable[[], bytes],
    storage: platform_providers.StorageProvider,
    db: Session,
    *,
    audit: bool = False,
) -> tuple[str, bool]:
    """Store a user's photo, record its key and commit.

    The read that checks the user ends before the upload is read and before the blob is written, so no
    transaction stays open across either. The image is cropped to its centred square, reduced to at most
    ``USER_IMAGE_SIZE`` pixels a side and re-encoded as WebP without its metadata, so the key is always
    ``{user_id}.webp``. A blob the row named under another key before is removed after the commit.

    Args:
        user_id: ID of the user whose photo is being saved.
        extension: The uploaded image's extension including the dot; only an allowed photo extension is accepted.
        read_data: Returns the image bytes, called only once the user read has ended.
        storage: The platform storage provider.
        db: Database session.
        audit: Record ``users.user.update``; set by the administrator's route, since a user's own photo is a
            personal record.

    Returns:
        The storage key of the saved photo, and whether it replaced a photo the user had.

    Raises:
        NotFoundError: If the user does not exist.
        UnsupportedMediaTypeError: If the extension is not an allowed image type.
        InvalidInputError: If the bytes are not a decodable image.
        DomainError: Whatever ``read_data`` raises when the upload fails validation.
    """
    extension = extension.lower()
    if extension not in core_file_uploads.IMAGE_CONTENT_TYPES:
        raise core_exceptions.UnsupportedMediaTypeError("Unsupported user image file type")

    if users_crud.get_user_by_id(user_id, db) is None:
        raise core_exceptions.NotFoundError("User not found")
    db.commit()

    data = read_data()
    data = core_file_uploads.encode_square_webp(data, max_side=users_constants.USER_IMAGE_SIZE)
    key = users_constants.photo_key(user_id)
    storage.save(
        users_constants.USER_IMAGE_STORAGE_AREA,
        key,
        data,
        core_file_uploads.IMAGE_CONTENT_TYPES[users_constants.USER_IMAGE_EXTENSION],
    )

    replaced = users_crud.replace_photo_key(user_id, key, db)
    if audit:
        _stage_photo_audit(user_id, db)
    db.commit()
    logger.debug("User photo saved", extra=core_logger.context(user_id=user_id))

    _delete_replaced_blob(user_id, replaced, key, storage)
    return key, replaced is not None


def upload_photo(
    user_id: uuid.UUID,
    filename: str | None,
    read_data: Callable[[], bytes],
    storage: platform_providers.StorageProvider,
    db: Session,
    *,
    audit: bool = False,
) -> bool:
    """Validate and store a user's uploaded photo as a square WebP, then record its key and commit.

    Args:
        user_id: ID of the user whose photo is being saved.
        filename: The uploaded file's name, whose extension must be an allowed image type.
        read_data: Reads and validates the uploaded image, so nothing is read from the request before the user and
            the extension are accepted and the user read has ended.
        storage: The platform storage provider.
        db: Database session.
        audit: Record ``users.user.update``; set by the administrator's route, since a user's own photo is a
            personal record.

    Returns:
        Whether the photo replaced one the user had.

    Raises:
        NotFoundError: If the user does not exist.
        InvalidInputError: If the upload has no filename.
        UnsupportedMediaTypeError: If the extension is not an allowed image type.
        PayloadTooLargeError: If ``read_data`` finds the upload over the size cap.
    """
    if users_crud.get_user_by_id(user_id, db) is None:
        raise core_exceptions.NotFoundError("User not found")

    if not filename:
        raise core_exceptions.InvalidInputError("Filename is required")

    # Defense-in-depth allow-list on the user-supplied extension. The upload reader still
    # validates the magic number, so a mismatched signature is rejected even if this passes.
    file_extension = os.path.splitext(filename)[1].lower()
    if file_extension not in core_file_uploads.IMAGE_CONTENT_TYPES:
        raise core_exceptions.UnsupportedMediaTypeError("Unsupported user image file type")

    return _store_photo(user_id, file_extension, read_data, storage, db, audit=audit)[1]


def read_photo(
    user_id: uuid.UUID, token: str, storage: platform_providers.StorageProvider, db: Session
) -> tuple[bytes, str]:
    """Read a user's stored photo when the signed token is valid.

    Args:
        user_id: The user whose photo to read.
        token: The signed access token minted when the user record was serialized.
        storage: The platform storage provider.
        db: Database session.

    Returns:
        The image bytes and their content type.

    Raises:
        NotFoundError: If the token is invalid or forged, or no photo is stored. Answered as a 404
            rather than a 403, so the response does not confirm the user id.
    """
    if not users_signing.verify_user_image_token(user_id, token):
        # Security-relevant: a forged token, or one replayed against another user. Logged at
        # warning so a probing pattern is visible.
        logger.warning(
            "Rejected a user photo request with an invalid signed token",
            extra=core_logger.context(user_id=user_id),
        )
        raise core_exceptions.NotFoundError("User photo not found")

    return read_stored_photo(user_id, storage, db)


def read_stored_photo(
    user_id: uuid.UUID, storage: platform_providers.StorageProvider, db: Session
) -> tuple[bytes, str]:
    """Read a user's stored photo, for a caller that has already decided the viewer may see it.

    The row names the photo, so a blob left under another extension is never served. The read
    transaction ends before the storage call.

    Args:
        user_id: The user whose photo to read.
        storage: The platform storage provider.
        db: Database session.

    Returns:
        The image bytes and their content type.

    Raises:
        NotFoundError: If no photo is stored.
    """
    key = users_crud.get_photo_key(user_id, db)
    # End the read transaction: storage is a network call.
    db.rollback()
    if not key:
        raise core_exceptions.NotFoundError("User photo not found")

    data = storage.get(users_constants.USER_IMAGE_STORAGE_AREA, key)
    if data is None:
        raise core_exceptions.NotFoundError("User photo not found")

    return data, core_file_uploads.IMAGE_CONTENT_TYPES.get(os.path.splitext(key)[1].lower(), "application/octet-stream")
