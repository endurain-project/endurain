"""Store the login photo kept as ``login.png`` as the square WebP an upload stores, as a startup data migration.

The data migration the ``migrations`` table tracks as row 21. A login photo is now stored as ``login.webp``, cropped
to its centred square of at most ``LOGIN_PHOTO_SIZE`` pixels a side. Revision ``b7d41e9a3c62`` registers the row
pending when a login photo is set; converting one image takes moments, so it runs at startup, before the API serves
a login page that would look for the new key.
"""

import jasil.runtime as platform_runtime
from sqlalchemy.orm import Session

import core.logger as core_logger
import migrations.service as migrations_service
import modules.server_settings.migration_service as server_settings_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this handler completes; revision ``b7d41e9a3c62`` adds the row.
MIGRATION_ID = 21


def convert_login_photo_to_webp(db: Session) -> None:
    """Convert the stored login photo, then mark the migration executed.

    Args:
        db: The startup session the migration row is read and marked in.
    """
    outcome = server_settings_migration.convert_former_login_photo(platform_runtime.get_active_platform().storage)
    migrations_service.mark_executed(MIGRATION_ID, db)
    log_context = core_logger.context(outcome=outcome, migration=MIGRATION_ID)
    if outcome is server_settings_migration.FormerLoginPhoto.UNREADABLE:
        logger.warning("The stored login photo could not be read, so it was removed", extra=log_context)
    else:
        logger.info("Converted the stored login photo to WebP", extra=log_context)
