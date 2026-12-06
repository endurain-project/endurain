"""Migration execution orchestration utilities."""

import asyncio
from collections.abc import Callable

import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.attempt_state as core_attempt_state
import core.logger as core_logger
import migrations.crud as migrations_crud

logger = core_logger.get_logger(__name__)

# Migration handlers keyed by migration ID. A migration ID with no handler is skipped here; a job of its own runs it.
_SYNC_MIGRATIONS: dict[int, Callable[[Session], None]] = {}

#: How long the job walking a data migration keeps the walk after its latest pass began. A job that stopped (dead
#: letter, lost worker) gives the walk up after it, to the job of a later hourly request.
CHAIN_LEASE_SECONDS = 3600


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


def _chain_key(walk: str) -> str:
    return core_attempt_state.key("migrations", walk, "chain")


def hold_chain(walk: str, event_id: str, state: platform_providers.StateProvider) -> bool:
    """Return whether the job of a request is the one walking a data migration, taking the walk when nobody holds it.

    Every hourly request of a walk still due queues a job that continues itself until the walk ends, so without a
    single holder the jobs would add up, one more each hour. The job holding the walk renews it at every pass; any
    other ends at once. With the platform state out of reach the job walks: the walk's own lock still keeps two passes
    from overlapping.

    Args:
        walk: The data migration, as its lock is named.
        event_id: The request's event, which every pass and continuation of its job carries.
        state: The platform state provider the holder is kept in.

    Returns:
        True when this job walks; False when the job of another request does.
    """
    key, holder = _chain_key(walk), event_id.encode()
    try:
        return state.expire_if_equals(key, holder, CHAIN_LEASE_SECONDS) or state.set_if_absent(
            key, holder, CHAIN_LEASE_SECONDS
        )
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not read which job walks a data migration; this one walks it",
            exc_info=err,
            extra=core_logger.context(walk=walk, event_id=event_id),
        )
        return True


def release_chain(walk: str, event_id: str, state: platform_providers.StateProvider) -> None:
    """Give up a walk the job of a request held, once it has ended, so the next request's job takes it at once.

    Args:
        walk: The data migration, as its lock is named.
        event_id: The request's event.
        state: The platform state provider the holder is kept in.
    """
    try:
        state.delete_if_equals(_chain_key(walk), event_id.encode())
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not give up the walk of a data migration; it lapses",
            exc_info=err,
            extra=core_logger.context(walk=walk, event_id=event_id),
        )
