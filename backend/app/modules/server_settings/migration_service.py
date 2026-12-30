"""The server-settings operations the login photo WebP data migration needs, and nothing else.

Imported only by ``app/migrations``. Each operation opens its own session.
"""

import enum

import jasil.providers as platform_providers

import core.database as core_database
import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import modules.server_settings.constants as server_settings_constants
import modules.server_settings.login_photo_service as server_settings_login_photo_service

#: The key the login photo was stored under before it was stored as WebP.
_FORMER_LOGIN_PHOTO_STORAGE_KEY = "login.png"


class FormerLoginPhoto(enum.StrEnum):
    """What became of the login photo stored under the former key."""

    CONVERTED = "converted"
    ABSENT = "absent"
    UNREADABLE = "unreadable"


def convert_former_login_photo(storage: platform_providers.StorageProvider) -> FormerLoginPhoto:
    """Store the login photo kept under the former key as the square WebP an upload stores, then delete it.

    The photo is cropped to its centred square and reduced to at most ``LOGIN_PHOTO_SIZE`` pixels a side; a smaller
    photo keeps its size, since an administrator chose it before the minimum existed. A photo that cannot be decoded
    could not be shown either, so it is removed as an administrator's removal would, with its audit row, and the login
    page shows the default photo. The former blob is deleted last, so a run that stopped converts it again.

    Args:
        storage: The platform storage provider.

    Returns:
        What became of the former photo.
    """
    area = server_settings_constants.LOGIN_PHOTO_STORAGE_AREA
    data = storage.get(area, _FORMER_LOGIN_PHOTO_STORAGE_KEY)
    if data is None:
        return FormerLoginPhoto.ABSENT
    try:
        webp = core_file_uploads.encode_square_webp(data, max_side=server_settings_constants.LOGIN_PHOTO_SIZE)
    except (
        core_exceptions.InvalidInputError,
        core_exceptions.UnsupportedMediaTypeError,
        core_exceptions.PayloadTooLargeError,
    ):
        with core_database.SessionLocal() as db:
            server_settings_login_photo_service.delete_login_photo(storage, db)
        outcome = FormerLoginPhoto.UNREADABLE
    else:
        server_settings_login_photo_service.store_login_photo_blob(webp, storage)
        outcome = FormerLoginPhoto.CONVERTED
    storage.delete(area, _FORMER_LOGIN_PHOTO_STORAGE_KEY)
    return outcome
