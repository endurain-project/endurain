"""Which errors stop a pass of a data migration for a later pass to retry, rather than fail what it was settling."""

import jasil.orm as jasil_orm
import jasil.providers as platform_providers
from sqlalchemy.exc import DBAPIError

import core.exceptions as core_exceptions

#: PostgreSQL SQLSTATEs of a statement a later pass gets past: a lock or statement timeout
#: (:data:`core.exceptions.DATABASE_TIMEOUT_SQLSTATES`, which an HTTP request answers as 503), and deadlock_detected and
#: serialization_failure, which an HTTP request answers as 500 but a pass retries.
BUSY_DATABASE_SQLSTATES = core_exceptions.DATABASE_TIMEOUT_SQLSTATES | {"40P01", "40001"}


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
