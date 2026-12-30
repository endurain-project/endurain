"""Resolve and persist activity locations, off the ingestion path.

Owns *when* an activity's location is resolved and *where* the result is stored.
It deliberately does not own *how* resolution happens: that is the platform's
:class:`~jasil.providers.GeocodingProvider`, which holds the upstream service
knowledge and the egress hardening that calling a third party requires, so this
module builds no provider URL, validates no host, throttles nothing and speaks no
HTTP.

Parsers emit an activity with no ``city``/``town``/``country``; the
``activity.created`` subscriber calls in here to resolve and persist the
location, and the scheduled backfill re-resolves any that were missed. Being a
subscriber (not part of parsing) keeps the parse path free of network I/O and
lets the work run durably/async when durable jobs are enabled.
"""

import time
import uuid
from datetime import datetime, timedelta

from jasil.providers import ClockProvider, GeocodingOutcome, GeocodingProvider
from sqlalchemy.orm import Session

import core.logger as core_logger
import core.pagination as core_pagination
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_geocoding.constants as activity_geocoding_constants

logger = core_logger.get_logger(__name__)

#: How long an activity whose location did not resolve waits before the backfill
#: looks it up again.
LOOKUP_RETRY_DELAY = timedelta(days=1)

#: The longest a lookup without a reservation key waits for its turn under the geocoding
#: rate limit, which every process sharing the platform state shares. A longer wait sends
#: nothing and the backfill ends its pass, so a worker is not held queueing behind the
#: limit. A lookup with a reservation key (the durable handler's) waits for no turn: it
#: books the next one and the job is deferred to it. The event-bus subscriber waits for none.
LOOKUP_MAX_WAIT_SECONDS = 5.0


def reverse_geocode(
    geocoding: GeocodingProvider,
    latitude: float | None,
    longitude: float | None,
    *,
    reservation_key: str | None = None,
    max_wait_seconds: float = LOOKUP_MAX_WAIT_SECONDS,
) -> GeocodingOutcome:
    """Reverse-geocode a ``(lat, lon)`` pair through the platform provider.

    Args:
        geocoding: The platform geocoding provider.
        latitude: Latitude in decimal degrees, or None.
        longitude: Longitude in decimal degrees, or None.
        reservation_key: Names a caller that can be deferred. The lookup then waits for no
            turn: when none is free it books the next one under this key, returns it as
            ``retry_at``, and runs at it when called again with the same key. Without a
            key the lookup waits up to ``max_wait_seconds`` for its turn.
        max_wait_seconds: The longest a lookup without a reservation key waits for its turn;
            0 never waits, so a caller on a shared pool leaves a held-back lookup to the backfill.

    Returns:
        The provider's outcome: the resolved place (any field may be ``None``);
        a final "nothing here", also when the coordinates are missing or
        geocoding is not configured; or, with ``retry_at`` set, a lookup the rate
        limit or an upstream failure held back. Never raises for an upstream
        failure, so it cannot fail the import or backfill that triggered it.
    """
    if latitude is None or longitude is None:
        return GeocodingOutcome()
    wait = 0 if reservation_key is not None else max_wait_seconds
    return geocoding.lookup(latitude, longitude, max_wait_seconds=wait, reservation_key=reservation_key)


def geocode_and_store_activity_location(
    activity_id: uuid.UUID,
    geocoding: GeocodingProvider,
    db: Session,
    *,
    reservation_key: str | None = None,
    max_wait_seconds: float = LOOKUP_MAX_WAIT_SECONDS,
) -> datetime | None:
    """Resolve and persist a created activity's location from its start point.

    Reads the activity's start point (a multisport activity carries its first leg's that has one),
    reverse-geocodes it, and writes ``city``/``town``/``country`` back to the row. No-ops for activities
    without a start point, when nothing resolves, or when the lookup was held back.

    Args:
        activity_id: The activity to geocode.
        geocoding: The platform geocoding provider.
        db: Database session.
        reservation_key: Passed to :func:`reverse_geocode`; set by a caller that defers a
            held-back lookup and comes back for it.
        max_wait_seconds: Passed to :func:`reverse_geocode`.

    Returns:
        When to look the location up again if the rate limit or an upstream
        failure held the lookup back, else None (stored, nothing resolved, or no
        start point).
    """
    start_point = activity_integration.get_activity_start_point(activity_id, db)
    if start_point is None:
        return None

    # End the read transaction before the network call so no connection is held
    # while the geocoder answers.
    db.commit()
    outcome = reverse_geocode(
        geocoding, *start_point, reservation_key=reservation_key, max_wait_seconds=max_wait_seconds
    )
    location = outcome.place
    if location is None:
        return outcome.retry_at

    if activity_integration.set_activity_location(
        activity_id,
        location.locality,
        location.sublocality,
        location.country,
        db,
    ):
        db.commit()
        logger.debug("Stored the resolved activity location", extra=core_logger.context(activity_id=str(activity_id)))
    return None


def backfill_missing_activity_locations(
    geocoding: GeocodingProvider,
    clock: ClockProvider,
    db: Session,
    *,
    time_budget: float = activity_geocoding_constants.BACKFILL_TIME_BUDGET_SECONDS,
) -> int:
    """Resolve locations for activities with a start point that still have none.

    Reconciliation net for the ``activity.created`` geocoding subscriber. It pages
    through the activities with a start point and an all-NULL location that are due a
    lookup, one (rate-limited) geocoding request at a time, so ``time_budget`` bounds how
    long a pass holds its thread. An activity without a start point is not a candidate.

    An activity whose lookup resolves nothing is deferred
    by :data:`LOOKUP_RETRY_DELAY` rather than retried every pass, so it neither
    occupies the budget nor is given up on. Geocoding that is not configured
    answers "nothing here" too, so the delay is bounded rather than permanent:
    once geocoding works, every deferred activity is reached within one delay.

    A lookup the rate limit or an upstream failure held back ends the pass and
    leaves its activity due, so the pass neither queues behind the limit nor keeps
    calling a failing upstream; the next scheduled run carries on.

    Args:
        geocoding: The platform geocoding provider.
        clock: The platform clock, for the due time and the retry time.
        db: Database session.
        time_budget: Seconds after which the pass stops, the lookup it is on finished; at
            least one is made. The remainder is picked up on the next scheduled run.

    Returns:
        The number of activities whose location was resolved and stored.
    """
    deadline = time.monotonic() + time_budget
    now = clock.now()
    retry_at = now + LOOKUP_RETRY_DELAY
    stored = 0
    lookups = 0
    deferred = 0
    held_back = False
    for candidates in core_pagination.iter_keyset_pages(
        lambda after_id: activity_integration.list_activities_missing_location(db, due_at=now, after_id=after_id),
        lambda ref: ref.id,
    ):
        unresolved: list[uuid.UUID] = []
        # The lookups below are network calls; do not hold the read transaction.
        db.commit()
        for ref in candidates:
            if lookups and time.monotonic() >= deadline:
                # Not looked up, so not deferred: still due on the next pass.
                break
            lookups += 1
            outcome = reverse_geocode(geocoding, ref.latitude, ref.longitude)
            if outcome.retry_at is not None:
                # No final answer, so not deferred: still due on the next pass.
                held_back = True
                break
            location = outcome.place
            if location is None or not (location.locality or location.sublocality or location.country):
                unresolved.append(ref.id)
                continue
            if activity_integration.set_activity_location(
                ref.id,
                location.locality,
                location.sublocality,
                location.country,
                db,
            ):
                db.commit()
                stored += 1

        if unresolved:
            activity_integration.defer_location_lookups(unresolved, retry_at, db)
            db.commit()
            deferred += len(unresolved)
        if held_back or (lookups and time.monotonic() >= deadline):
            break

    extra = core_logger.context(stored=stored, lookups=lookups, deferred=deferred, held_back=held_back)
    if stored:
        logger.info("Geocoding scheduler pass complete", extra=extra)
    else:
        logger.debug("Geocoding scheduler pass complete", extra=extra)
    return stored
