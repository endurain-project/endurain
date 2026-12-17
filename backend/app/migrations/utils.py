"""Migration execution orchestration utilities."""

import asyncio
from collections.abc import Callable

from sqlalchemy.orm import Session

import core.logger as core_logger
import migrations.crud as migrations_crud
import migrations.login_photo_webp as migrations_login_photo_webp
import migrations.lost_strava_copies as migrations_lost_strava_copies

logger = core_logger.get_logger(__name__)

# Migration handlers keyed by migration ID. A migration ID with no handler is skipped here; a job of its own runs it.
_SYNC_MIGRATIONS: dict[int, Callable[[Session], None]] = {
    migrations_lost_strava_copies.MIGRATION_ID: migrations_lost_strava_copies.make_lost_strava_copies_private,
    migrations_login_photo_webp.MIGRATION_ID: migrations_login_photo_webp.convert_login_photo_to_webp,
}


async def check_migrations_not_executed(
    db: Session,
) -> None:
    """Check and execute any pending migrations.

    Iterates over unexecuted migrations and runs each migration handler in
    order. Handlers run on a worker thread: they do
    blocking work (provider calls, file handling) that would otherwise stall the
    startup event loop, and the file validators refuse a thread that runs one.

    Args:
        db: Database session.

    Returns:
        None.
    """
    migrations_not_executed = migrations_crud.get_migrations_not_executed(db)

    if not migrations_not_executed:
        return

    for migration in migrations_not_executed:
        log_context = core_logger.context(migration=migration.name)
        if migration.id not in _SYNC_MIGRATIONS:
            logger.info(
                "Migration not executed; startup has no handler for it, so a job of its own runs it", extra=log_context
            )
            continue
        logger.info("Migration not executed; it will be executed", extra=log_context)
        await asyncio.to_thread(_SYNC_MIGRATIONS[migration.id], db)
