"""Which errors stop a pass of a data migration for a later pass to retry, rather than fail what it was settling."""

import uuid

import jasil.orm as jasil_orm
import jasil.providers as platform_providers
from sqlalchemy.exc import DBAPIError

import core.attempt_state as core_attempt_state
import core.exceptions as core_exceptions
import core.logger as core_logger

logger = core_logger.get_logger(__name__)

#: PostgreSQL SQLSTATEs of a statement a later pass gets past: a lock or statement timeout
#: (:data:`core.exceptions.DATABASE_TIMEOUT_SQLSTATES`, which an HTTP request answers as 503), and deadlock_detected and
#: serialization_failure, which an HTTP request answers as 500 but a pass retries.
BUSY_DATABASE_SQLSTATES = core_exceptions.DATABASE_TIMEOUT_SQLSTATES | {"40P01", "40001"}

#: Counted failures (:func:`is_counted`) of one item after which a walk settles it as a failure instead of retrying it.
MAX_RETRIED_FAILURES = 5

#: How long the counted failures of an item are kept after the latest: longer than the hourly request that resumes a
#: walk such a failure stopped.
_RETRIED_COUNT_TTL_SECONDS = 24 * 3600


def is_busy(err: Exception) -> bool:
    """Return whether an error means a dependency is busy for now, which a retry after a short wait gets past.

    Args:
        err: What a pass raised.

    Returns:
        True for a service that is unavailable, and for a deadlock, a serialization failure, a lock timeout or a
        statement timeout in the database.
    """
    if isinstance(err, core_exceptions.ServiceUnavailableError):
        return True
    return isinstance(err, DBAPIError) and getattr(err.orig, "sqlstate", None) in BUSY_DATABASE_SQLSTATES


def is_outage(err: Exception) -> bool:
    """Return whether an error means a dependency is out of reach or busy, so a later pass may get past it.

    Storage refusals count too: a misconfigured store would otherwise settle every item without doing its work. So does
    the platform state, which a walk keeps its totals and position in and which the work it settles may read.

    Args:
        err: What settling one item raised.

    Returns:
        True for storage, the platform state or the database that is unavailable, and for a busy dependency
        (:func:`is_busy`).
    """
    return (
        isinstance(
            err, platform_providers.StorageBackendUnavailableError | platform_providers.StateBackendUnavailableError
        )
        or jasil_orm.is_database_unavailable(err)
        or is_busy(err)
    )


def is_counted(err: Exception) -> bool:
    """Return whether an outage is counted against the item it stopped.

    A storage refusal can be one object's: a file a permission or a bucket policy refuses while every other file
    reads. Counting it lets the walk settle that item. Storage out of reach (no connection, a timeout, a 5xx, a
    throttled call) stops each pass at its first item whichever it is, so it is not counted, and the walk resumes
    where it stopped once storage is back (:func:`jasil.providers.is_storage_unavailable` tells the two apart).

    Args:
        err: An outage (:func:`is_outage`).

    Returns:
        True for a busy dependency and for a storage refusal; False for storage, a database or a platform state out of
        reach.
    """
    return is_busy(err) or (
        isinstance(err, platform_providers.StorageBackendUnavailableError)
        and not platform_providers.is_storage_unavailable(err)
    )


def _retried_count_key(walk: str, item_id: uuid.UUID) -> str:
    return core_attempt_state.key("migrations", f"{walk}:retried", str(item_id))


def is_retried(err: Exception, walk: str, item_id: uuid.UUID, state: platform_providers.StateProvider) -> bool:
    """Return whether an error stops a walk's pass for a later one to retry the item, counting the failure.

    An outage is retried. One that is counted (:func:`is_counted`) is retried until it has stopped the same item
    :data:`MAX_RETRIED_FAILURES` times; while the state is out of reach the failure is not counted and is retried.

    Args:
        err: What settling the item raised.
        walk: The walk's name, which keeps its counts apart from another walk's.
        item_id: The item.
        state: The platform state provider the count is kept in.

    Returns:
        True when the pass is to stop with the item not settled; False when the error is a failure of the item.
    """
    if not is_outage(err):
        return False
    if not is_counted(err):
        return True
    try:
        failures = state.incr(_retried_count_key(walk, item_id), ttl_seconds=_RETRIED_COUNT_TTL_SECONDS)
    except platform_providers.StateBackendUnavailableError as state_err:
        logger.warning(
            "Could not count a retried failure of an item; it is retried",
            exc_info=state_err,
            extra=core_logger.context(walk=walk, item_id=item_id),
        )
        return True
    return failures < MAX_RETRIED_FAILURES


def forget_retried_failures(walk: str, item_id: uuid.UUID, state: platform_providers.StateProvider) -> None:
    """Drop the failures counted for a settled item; while the state is out of reach the count expires.

    Args:
        walk: The walk's name.
        item_id: The item.
        state: The platform state provider the count is kept in.
    """
    try:
        state.delete(_retried_count_key(walk, item_id))
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not drop the failures counted for an item; the count expires",
            exc_info=err,
            extra=core_logger.context(walk=walk, item_id=item_id),
        )
