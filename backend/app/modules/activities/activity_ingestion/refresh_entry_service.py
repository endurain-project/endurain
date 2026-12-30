"""Entry point for a provider refresh: pull recent activities from linked providers.

Fans a refresh out across the providers registered on
:mod:`~modules.activities.activity_ingestion.provider_registry`. It names no
provider: doing so is what made activities and Strava/Garmin mutually dependent,
since both providers import back into the ingestion seam.

Synchronous and session-less. The caller is a job body on a worker thread, the
provider adapters wrap blocking HTTP clients, and each provider opens a short
session per unit of work, so no database transaction is held across a provider
round trip.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import jasil.orm as jasil_orm
import jasil.providers as platform_providers
from sqlalchemy.exc import SQLAlchemyError

import core.exceptions as core_exceptions
import core.logger as core_logger
import core.sync_range as core_sync_range
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.provider_registry as activity_ingestion_provider_registry

logger = core_logger.get_logger(__name__)

# How far back a refresh looks when the job names no window.
_REFRESH_WINDOW = timedelta(days=1)

# How long a refresh waits when a provider is rate limited and cannot say when the limit clears.
_DEFAULT_DEFERRAL = timedelta(minutes=15)


class RefreshDeferredError(Exception):
    """A provider is rate limited, so the refresh waits for the limit to clear instead of failing.

    Attributes:
        retry_at: When the refresh may run again: the latest instant any rate-limited provider reported.
    """

    def __init__(self, retry_at: datetime) -> None:
        """Record when the refresh may run again.

        Args:
            retry_at: When the limit clears.
        """
        super().__init__(f"Provider rate limited until {retry_at.isoformat()}")
        self.retry_at = retry_at


def resolve_window(window_start: datetime | None, window_end: datetime | None) -> tuple[datetime, datetime]:
    """Return the window a refresh covers, filling in what the job did not name.

    Args:
        window_start: Start of the window, or ``None`` for a day before ``window_end``.
        window_end: End of the window, or ``None`` for now.

    Returns:
        ``(start, end)``.
    """
    end = window_end or datetime.now(UTC)
    return window_start or end - _REFRESH_WINDOW, end


def _select_providers(
    user_id: uuid.UUID, provider: str | None
) -> tuple[activity_ingestion_provider_registry.ActivityProvider, ...]:
    """Return the providers a refresh asks: the one it names, or every registered one.

    Args:
        user_id: The user the refresh is for, named in the log.
        provider: The provider the refresh names, or ``None`` for every registered one.

    Returns:
        The providers in registration order; empty when ``provider`` is ``None`` and none is registered.

    Raises:
        ProcessingError: When a named provider is not registered in this process.
    """
    if provider is not None:
        selected = activity_ingestion_provider_registry.get(provider)
        if selected is None:
            logger.debug(
                "Refresh asked for a provider that is not registered in this process",
                extra=core_logger.context(user_id=user_id, provider=provider),
            )
            raise core_exceptions.ProcessingError()
        return (selected,)
    providers = activity_ingestion_provider_registry.registered()
    if not providers:
        logger.debug("Refresh requested with no providers registered", extra=core_logger.context(user_id=user_id))
    return providers


def window_limit(user_id: uuid.UUID, provider: str | None) -> core_sync_range.WindowLimit:
    """Return the limit a refresh walks its window by: the named provider's, or the strictest registered one.

    The strictest limit is the one with the fewest days per chunk, so with no provider named every provider is
    asked for windows it accepts; among equal limits the first registered wins.

    Args:
        user_id: The user the refresh is for, named in the log.
        provider: The provider the refresh names, or ``None`` for one that syncs every registered provider.

    Returns:
        The declared limit; ``WindowLimit(None)`` when no provider is named and none is registered.

    Raises:
        ProcessingError: When a named provider is not registered in this process.
    """
    providers = _select_providers(user_id, provider)
    if not providers:
        return core_sync_range.WindowLimit(None)
    return min((candidate.window for candidate in providers), key=core_sync_range.WindowLimit.chunk_days)


def sync_linked_providers(
    user_id: uuid.UUID,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    *,
    provider: str | None = None,
    touch: Callable[[], None],
) -> list[activity_schema.ActivityRead]:
    """Fetch a window of activities from the user's linked providers.

    A provider the user has not linked returns nothing rather than failing, so
    one unlinked integration does not fail the whole refresh. A provider that
    raises is logged and the remaining providers still run, but the sync then
    fails, so the durable runner retries it with backoff (or the job is recorded
    as failed when nothing retries). A provider that is rate limited is not a
    failure: the sync is deferred until the limit clears, because a retry would meet
    the same limit and use up the attempts.

    Args:
        user_id: The user whose providers to sync.
        window_start: Start of the window; defaults to a day before ``window_end``.
        window_end: End of the window; defaults to now.
        provider: Sync only this provider; ``None`` syncs every registered one.
        touch: Called by each provider after each activity it handled, so the job stays alive while a long
            window runs.

    Returns:
        The activities the providers produced, in registration order.

    Raises:
        ProcessingError: When a named provider is not registered in this process
            (a worker that lacks a registration the API has would otherwise
            complete the job having synced nothing), or when any provider's
            fetch raised.
        JobClaimLostError: When ``touch`` finds the job taken over or closed; the pass ends without
            trying the remaining providers.
        RefreshDeferredError: When no provider failed otherwise but at least one is
            rate limited.
    """
    start, end = resolve_window(window_start, window_end)

    providers = _select_providers(user_id, provider)

    activities: list[activity_schema.ActivityRead] = []
    first_failure: Exception | None = None
    retry_at: datetime | None = None
    for candidate in providers:
        try:
            produced = candidate.fetch_window(user_id, start, end, touch)
        except core_exceptions.JobClaimLostError:
            # The job is another worker's now: not a provider failure, and the caller stops without writing to it.
            raise
        except core_exceptions.TooManyRequestsError as err:
            # The provider reported the limit when it was hit, and the job's deferral is logged once.
            logger.debug(
                "Provider is rate limited; the refresh waits for the limit to clear",
                extra=core_logger.context(user_id=user_id, provider=candidate.name, retry_at=err.retry_at),
            )
            clears = err.retry_at or datetime.now(UTC) + _DEFAULT_DEFERRAL
            retry_at = max(retry_at, clears) if retry_at else clears
            continue
        except (SQLAlchemyError, platform_providers.StorageBackendUnavailableError) as err:
            if jasil_orm.is_database_unavailable(err) or platform_providers.is_storage_unavailable(err):
                # An outage is a degraded dependency, not a defect: the job runner defers the refresh.
                logger.warning(
                    "Provider refresh failed; continuing with the remaining providers",
                    extra=core_logger.context(user_id=user_id, provider=candidate.name, error=type(err).__name__),
                )
            else:
                logger.error(
                    "Provider refresh failed; continuing with the remaining providers",
                    exc_info=err,
                    extra=core_logger.context(user_id=user_id, provider=candidate.name),
                )
            first_failure = first_failure or err
            continue
        except Exception as err:
            logger.error(
                "Provider refresh failed; continuing with the remaining providers",
                exc_info=err,
                extra=core_logger.context(user_id=user_id, provider=candidate.name),
            )
            first_failure = first_failure or err
            continue
        activities.extend(activity for activity in (produced or []) if activity is not None)

    if first_failure is not None:
        # Raised only after every provider was tried, so one outage does not starve
        # the others; the retry re-reads the window, and ingestion dedup makes
        # that a no-op for what already arrived.
        raise core_exceptions.ProcessingError() from first_failure
    if retry_at is not None:
        raise RefreshDeferredError(retry_at)

    return activities
