"""Store the activities' descriptions and private notes as written instead of escaped, as a startup data migration.

The data migration the ``migrations`` table tracks as row 27. Revision ``2f9b7e4c6d18`` registers the row pending when a
stored text holds an escaped character. Only those texts are read, and one takes microseconds to clean, so it runs at
startup, before the API serves a text to an editor.
"""

from sqlalchemy.orm import Session

import core.logger as core_logger
import migrations.service as migrations_service
import modules.activities.activity.migration_service as activity_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this handler completes; revision ``2f9b7e4c6d18`` adds the row.
MIGRATION_ID = 27


def rewrite_escaped_activity_text(db: Session) -> None:
    """Rewrite the stored text, then mark the migration executed.

    Args:
        db: The startup session the migration row is read and marked in.
    """
    rewritten = activity_migration.rewrite_escaped_text(db)
    migrations_service.mark_executed(MIGRATION_ID, db)
    logger.info(
        "Stored the text of the activities as written",
        extra=core_logger.context(rewritten=rewritten, migration=MIGRATION_ID),
    )
