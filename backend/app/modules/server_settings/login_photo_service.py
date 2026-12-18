"""The login page photo: upload, removal and serving."""

import jasil.audit as jasil_audit
import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import core.logger as core_logger
import modules.server_settings.audit_actions as server_settings_audit_actions
import modules.server_settings.constants as server_settings_constants
import modules.server_settings.crud as server_settings_crud
import modules.server_settings.schema as server_settings_schema
import modules.server_settings.service as server_settings_service

logger = core_logger.get_logger(__name__)


def upload_login_photo(
    data: bytes, storage: platform_providers.StorageProvider, db: Session
) -> tuple[server_settings_schema.LoginPhotoRead, bool]:
    """Save the custom login page photo and mark it as set.

    The blob is written before the settings row is locked, so storage latency never
    holds the lock. A blob without the flag is invisible, whereas a flag without a
    blob would point the login page at nothing, so the flag is committed last. The
    image is cropped to its centred square, reduced to ``LOGIN_PHOTO_SIZE`` pixels a
    side and re-encoded as WebP without its metadata.

    Args:
        data: The image bytes, already read and validated by the router.
        storage: The platform storage provider.
        db: Database session.

    Returns:
        The stored photo's version, and whether it replaced a login photo.

    Raises:
        PayloadTooLargeError: If the image exceeds the login-photo size cap.
        UnsupportedMediaTypeError: If the bytes are not a JPEG, PNG or WebP image.
        InvalidInputError: If the image cannot be decoded, or its shorter side is under ``LOGIN_PHOTO_SIZE``.
        ServiceUnavailableError: If the settings row does not exist.
    """
    if len(data) > server_settings_constants.LOGIN_PHOTO_MAX_BYTES:
        raise core_exceptions.PayloadTooLargeError("Login photo is too large")
    if core_file_uploads.sniff_image_type(data) is None:
        raise core_exceptions.UnsupportedMediaTypeError("Login photo must be a JPEG, PNG or WebP image")
    store_login_photo_blob(
        core_file_uploads.encode_square_webp(
            data,
            max_side=server_settings_constants.LOGIN_PHOTO_SIZE,
            min_side=server_settings_constants.LOGIN_PHOTO_SIZE,
        ),
        storage,
    )
    version, replaced = server_settings_crud.set_login_photo(True, db)
    jasil_audit.stage(db, server_settings_audit_actions.LOGIN_PHOTO_UPDATE)
    db.commit()
    logger.info("Login photo uploaded")
    return server_settings_schema.LoginPhotoRead(version=version), replaced


def store_login_photo_blob(webp: bytes, storage: platform_providers.StorageProvider) -> None:
    """Write the login photo blob, without touching the flag.

    Args:
        webp: The photo, already encoded as WebP.
        storage: The platform storage provider.
    """
    storage.save(
        server_settings_constants.LOGIN_PHOTO_STORAGE_AREA,
        server_settings_constants.LOGIN_PHOTO_STORAGE_KEY,
        webp,
        core_file_uploads.IMAGE_CONTENT_TYPES[".webp"],
    )


def delete_login_photo(storage: platform_providers.StorageProvider, db: Session) -> None:
    """Remove the custom login page photo and mark it as unset.

    The flag is cleared and committed first, so the photo stops being served at once
    and the settings row is not locked while storage is called. The blob is deleted
    afterwards; if that fails it is an unreferenced leftover that the next upload
    overwrites.

    Args:
        storage: The platform storage provider.
        db: Database session.

    Raises:
        ServiceUnavailableError: If the settings row does not exist.
    """
    server_settings_crud.set_login_photo(False, db)
    jasil_audit.stage(db, server_settings_audit_actions.LOGIN_PHOTO_DELETE)
    db.commit()
    try:
        storage.delete(
            server_settings_constants.LOGIN_PHOTO_STORAGE_AREA, server_settings_constants.LOGIN_PHOTO_STORAGE_KEY
        )
    except platform_providers.StorageBackendUnavailableError as err:
        logger.warning("Login photo blob could not be deleted; it is no longer served", exc_info=err)
    logger.info("Login photo deleted")


def get_login_photo_version(db: Session) -> int | None:
    """Return the settings version that identifies the current login photo.

    Every photo upload or removal bumps the settings version, so it serves as the
    photo's entity tag without reading the image.

    Args:
        db: Database session.

    Returns:
        The version, or None when no custom photo is set.

    Raises:
        ServiceUnavailableError: If the settings row does not exist.
    """
    settings = server_settings_service.get_server_settings(db)
    # End the read transaction: the caller may go on to read storage.
    db.rollback()
    return settings.version if settings.login_photo_set else None


def read_login_photo(storage: platform_providers.StorageProvider) -> tuple[bytes, str] | None:
    """Return the custom login page photo.

    Args:
        storage: The platform storage provider.

    Returns:
        The WebP bytes and their media type, or None when no photo is stored.
    """
    data = storage.get(
        server_settings_constants.LOGIN_PHOTO_STORAGE_AREA, server_settings_constants.LOGIN_PHOTO_STORAGE_KEY
    )
    if data is None:
        return None
    return data, core_file_uploads.IMAGE_CONTENT_TYPES[".webp"]
