"""Generate, backfill, regenerate, and delete activity map thumbnails.

The behavioural core of the subsystem. Rendering (:mod:`render`) produces bytes;
this module persists/removes them through the platform ``StorageProvider`` and
records the storage *key* on the activity. It also owns the reconciling backfill
(requested hourly, run by a subscriber of the request and bounded in time per pass, guarded
by the ``LockProvider`` so a single replica runs it), the daily reconciliation of the storage area against
the activity rows (:func:`sweep_orphaned_thumbnails` and :func:`clear_references_to_missing_blobs`) and
the full regeneration triggered when tile settings change.

Sessions are opened by the entry point (``integration_service``) and passed down.
"""

import functools
import time
import uuid
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Protocol

import jasil.jobs as platform_jobs
import jasil.providers as platform_providers
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import core.blob_sweep as core_blob_sweep
import core.config as core_config
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.activities.activity_thumbnail.constants as activity_thumbnail_constants
import modules.activities.activity_thumbnail.contracts as activity_thumbnail_contracts
import modules.activities.activity_thumbnail.event_publishers as activity_thumbnail_event_publishers
import modules.activities.activity_thumbnail.render as activity_thumbnail_render
import modules.activities.activity_thumbnail.signing as activity_thumbnail_signing
import modules.server_settings.constants as server_settings_constants
import modules.server_settings.integration_service as server_settings_integration

logger = core_logger.get_logger(__name__)

#: An activity needs a start and an end point to draw a track.
_MIN_WAYPOINTS = 2

#: How long an activity that ended a backfill pass without a thumbnail waits
#: before the next pass tries it again.
THUMBNAIL_RETRY_DELAY = timedelta(hours=6)

#: Lock shared by the backfill and the full regeneration, so only one of them touches the thumbnails at a
#: time across replicas. Both take it themselves: a backfill that finds it held is skipped, because the next
#: request asks again, while a regeneration that finds it held must be retried.
BACKFILL_LOCK_NAME = "thumbnail_backfill"


def _waypoint_count(lines: Sequence[activity_streams_contracts.RouteLine]) -> int:
    """Return how many points a route has across its lines.

    Args:
        lines: The route's lines.

    Returns:
        The number of points.
    """
    return sum(len(line.points) for line in lines)


class _ActivityPageFetcher(Protocol):
    """Activity scan that returns one keyset-paginated page of thumbnail references."""

    def __call__(
        self, db: Session, *, after_id: uuid.UUID | None, limit: int
    ) -> list[activity_contracts.ActivityThumbnailRef]:
        """Return the page of references following ``after_id``."""
        ...


def _iter_activity_pages(
    fetch_page: _ActivityPageFetcher, db: Session
) -> Iterator[Sequence[activity_contracts.ActivityThumbnailRef]]:
    """Yield every non-empty page returned by an activity scan.

    Args:
        db: Database session.
        fetch_page: Activity scan operation to page through.

    Yields:
        Non-empty pages of activity thumbnail references, ordered by id.

    Returns:
        Non-empty pages of thumbnail references, ordered by id.
    """
    yield from core_pagination.iter_keyset_pages(
        lambda after_id: fetch_page(db, after_id=after_id, limit=core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE),
        lambda ref: ref.id,
    )


def _iter_activities_without_thumbnail(
    due_at: datetime, db: Session
) -> Iterator[Sequence[activity_contracts.ActivityThumbnailRef]]:
    """Yield pages of activities that have no thumbnail key and are due an attempt.

    Pages rather than rows: the caller batch-loads each page's routes in one
    query. The cursor always advances past the page it just read — re-reading
    from the last unrendered id would loop forever on a page whose activities
    have no route to render.

    Args:
        due_at: Activities deferred past this instant are skipped.
        db: Database session.

    Yields:
        Non-empty lists of thumbnail references, ascending by activity id.

    Returns:
        Pages of thumbnail references, in id order.
    """
    yield from _iter_activity_pages(
        functools.partial(activity_integration.list_activities_without_thumbnail, due_at=due_at), db
    )


def resolve_tile_settings(db: Session) -> tuple[str, str, str | None]:
    """Resolve tile URL, background color, and (decrypted) API key.

    Args:
        db: Database session used to read server settings.

    Returns:
        A ``(tile_url, background_color, api_key)`` tuple, using built-in
        defaults when server settings are unavailable.
    """
    settings = server_settings_integration.get_tile_server_settings(db)
    return (
        settings.tile_url or server_settings_constants.DEFAULT_TILE_URL,
        settings.background_color or activity_thumbnail_render.DEFAULT_BG_COLOR,
        settings.api_key,
    )


def generate_and_store_thumbnail(
    activity_id: uuid.UUID,
    lines: Sequence[activity_streams_contracts.RouteLine],
    storage: platform_providers.StorageProvider,
    db: Session,
    *,
    tile_url: str,
    background_color: str,
    api_key: str | None,
) -> str | None:
    """Render, persist, and record an activity thumbnail.

    Renders the map to WebP bytes, saves them through the storage provider under
    the activity's key, and stores that key on the activity row.

    Args:
        activity_id: Target activity ID.
        lines: The route's lines, each in its sport.
        storage: The blob-storage provider.
        db: Database session used to persist the key.
        tile_url: Tile URL template.
        background_color: Map canvas background color.
        api_key: Optional tile-provider API key.

    Returns:
        The stored storage key, or ``None`` when rendering was skipped/failed.
    """
    # End the read transaction before the tile fetches: it would otherwise pin a
    # pool connection and a snapshot for as long as the tile server takes.
    db.commit()
    data = activity_thumbnail_render.render_activity_thumbnail(
        activity_id,
        lines,
        tile_url=tile_url,
        background_color=background_color,
        api_key=api_key,
        user_agent=f"Endurain {core_config.API_VERSION} - StaticMap backend thumbnail generator",
    )
    if data is None:
        return None
    key = activity_thumbnail_signing.thumbnail_key(activity_id)
    storage.save(
        activity_thumbnail_constants.THUMBNAIL_STORAGE_AREA,
        key,
        data,
        activity_thumbnail_render.THUMBNAIL_CONTENT_TYPE,
    )
    if not activity_integration.set_thumbnail_key(activity_id, key, db):
        # The activity was deleted while the tiles rendered, and its cleanup event
        # may already have run, so nothing else names this blob.
        storage.delete(activity_thumbnail_constants.THUMBNAIL_STORAGE_AREA, key)
        return None
    db.commit()
    logger.debug("Thumbnail stored", extra=core_logger.context(activity_id=activity_id))
    return key


def request_missing_thumbnail_backfill(now: datetime, db: Session) -> None:
    """Ask for one pass that renders the thumbnails still missing.

    Nothing is rendered here: the subscribers of the request run the pass, on an enrichment worker or on
    the in-process network subscriber pool. The request is named after the hour it is made in, so the hourly tick
    and the start of every replica within one hour queue a single pass between them.

    Args:
        now: The current time, which names the request.
        db: Database session the request is published with.
    """
    activity_thumbnail_event_publishers.publish_backfill_requested(
        db, commit=db.commit, event_id=f"thumbnail-backfill-{now.astimezone(UTC):%Y%m%d%H}"
    )
    logger.debug("Thumbnail backfill: requested a pass")


def generate_thumbnail_for_activity(
    activity_id: uuid.UUID,
    user_id: uuid.UUID | None,
    storage: platform_providers.StorageProvider,
    db: Session,
) -> activity_thumbnail_contracts.GenerateOutcome:
    """Read an activity's route and render and store its thumbnail.

    A no-op for an activity that already has a thumbnail key, so a thumbnail the backfill rendered first is
    not rendered again, and for an activity without at least two GPS waypoints, so non-GPS activities cost
    nothing. A caller that has retired the key of an activity whose route moved therefore gets the new route
    rendered, and a caller that has not gets nothing for free.

    Args:
        activity_id: The activity to generate a thumbnail for.
        user_id: The owning user, recorded when the generation is skipped; the render itself is not theirs.
        storage: The blob-storage provider.
        db: Database session.

    Returns:
        The outcome: the activity's storage key (freshly stored or already there,
        ``None`` when nothing is stored) and whether this call stored a new render.
    """
    existing_key = activity_integration.get_thumbnail_key(activity_id, db)
    if existing_key is not None:
        logger.debug(
            "Skipping thumbnail generation: already stored", extra=core_logger.context(activity_id=activity_id)
        )
        return activity_thumbnail_contracts.GenerateOutcome(key=existing_key, stored=False)
    rendered_key = render_thumbnail(activity_id, user_id, storage, db)
    return activity_thumbnail_contracts.GenerateOutcome(key=rendered_key, stored=rendered_key is not None)


def render_thumbnail(
    activity_id: uuid.UUID,
    user_id: uuid.UUID | None,
    storage: platform_providers.StorageProvider,
    db: Session,
) -> str | None:
    """Render an activity's thumbnail from its current route and store it, replacing any stored one.

    The storage key is the activity's, so a new render overwrites the old image in place and the activity never
    shows no thumbnail in between.

    Args:
        activity_id: The activity.
        user_id: The owning user when known, recorded when the render is skipped.
        storage: The blob-storage provider.
        db: Database session.

    Returns:
        The storage key, or ``None`` when the activity has fewer than two GPS waypoints or the render was skipped.

    Raises:
        ServiceUnavailableError: When the tile server did not serve every tile.
        ProcessingError: When the render was attempted and failed otherwise.
    """
    lines = activity_streams_integration.get_routes_for_activities([activity_id], db).get(activity_id, [])
    waypoint_count = _waypoint_count(lines)
    if waypoint_count < _MIN_WAYPOINTS:
        # Logged because "my activity has no thumbnail" is otherwise
        # indistinguishable from a failure.
        logger.debug(
            "Skipping thumbnail generation: too few GPS waypoints",
            extra=core_logger.context(
                activity_id=activity_id,
                user_id=user_id,
                waypoint_count=waypoint_count,
                minimum_waypoints=_MIN_WAYPOINTS,
            ),
        )
        return None
    tile_url, background_color, api_key = resolve_tile_settings(db)
    return generate_and_store_thumbnail(
        activity_id,
        lines,
        storage,
        db,
        tile_url=tile_url,
        background_color=background_color,
        api_key=api_key,
    )


def locate_on_thumbnails(
    moments: Mapping[uuid.UUID, tuple[uuid.UUID, int]], db: Session
) -> dict[uuid.UUID, tuple[float, float]]:
    """Return where on the thumbnail of several activities their athlete was at a moment of each.

    Args:
        moments: For each activity with a thumbnail, the moment to find: the activity that was recording, itself or
            one of its legs, and the milliseconds from the start of that one.
        db: Database session.

    Returns:
        The share of the width from the left and of the height from the top, by activity; one whose thumbnail does not
        draw the leg that was recording is absent.
    """
    return {
        activity_id: activity_thumbnail_render.locate_on_thumbnail(outline)
        for activity_id, outline in activity_streams_integration.outline_routes(moments, db).items()
    }


def read_activity_thumbnail(activity_id: uuid.UUID, token: str, storage: platform_providers.StorageProvider) -> bytes:
    """Return an activity's thumbnail bytes when the signed token is valid.

    Args:
        activity_id: The activity whose thumbnail to read.
        token: The signed access token minted at serialization time.
        storage: The blob-storage provider.

    Returns:
        The stored WebP thumbnail bytes.

    Raises:
        NotFoundError: When the token is invalid/forged or no thumbnail exists
            (404 rather than 403 avoids confirming the resource to an
            unauthorized caller).
    """
    if not activity_thumbnail_signing.verify_thumbnail_token(activity_id, token):
        # Security-relevant: either a forged token or one replayed against a
        # different activity. Logged at warning so a probing pattern is visible.
        logger.warning(
            "Rejected a thumbnail request with an invalid signed token",
            extra=core_logger.context(activity_id=activity_id),
        )
        raise core_exceptions.AccessConcealedError("Thumbnail not found")

    data = storage.get(
        activity_thumbnail_constants.THUMBNAIL_STORAGE_AREA,
        activity_thumbnail_signing.thumbnail_key(activity_id),
    )
    if data is None:
        raise core_exceptions.NotFoundError("Thumbnail not found")
    return data


def delete_activity_thumbnail(activity_id: uuid.UUID, storage: platform_providers.StorageProvider) -> None:
    """Delete an activity's stored thumbnail blob.

    The key is derived from the activity ID, so the (possibly already deleted)
    activity row is not needed. Idempotent: deleting a key with no blob behind it
    is a no-op for every storage backend.

    Args:
        activity_id: The activity whose thumbnail should be removed.
        storage: The blob-storage provider.
    """
    storage.delete(
        activity_thumbnail_constants.THUMBNAIL_STORAGE_AREA, activity_thumbnail_signing.thumbnail_key(activity_id)
    )


def delete_and_regenerate_all_activity_thumbnails(
    storage: platform_providers.StorageProvider,
    lock: platform_providers.LockProvider,
    clock: platform_providers.ClockProvider,
    db: Session,
) -> None:
    """Delete all existing thumbnails and regenerate from scratch.

    Called when the tile server settings change and the admin has
    enabled automatic thumbnail regeneration. Deletes every stored
    thumbnail blob through the storage provider, clears the DB
    references, then triggers a full regeneration pass. A failure on one
    activity is logged and the pass continues.

    Args:
        storage: The blob-storage provider.
        lock: The coordination lock provider.
        clock: The platform clock.
        db: Database session.

    Raises:
        ConflictError: When another replica holds the backfill lock.
        LeaseLostError: When the durable job loses its lease before every thumbnail is deleted.
    """
    with lock.try_acquire(BACKFILL_LOCK_NAME) as acquired:
        if not acquired:
            # Dropping the request would leave the old tiles in every thumbnail,
            # so the caller is told; a durable job retries with backoff.
            logger.debug("Thumbnail regeneration: another replica holds the backfill lock")
            raise core_exceptions.ConflictError("Thumbnail generation is already running")
        _delete_all_thumbnails(storage, db)
        _run_missing_thumbnail_generation(storage, clock.now(), db)


def _delete_all_thumbnails(storage: platform_providers.StorageProvider, db: Session) -> None:
    """Delete every stored thumbnail blob, then clear the keys that named them.

    Args:
        storage: The blob-storage provider.
        db: Database session.

    Raises:
        LeaseLostError: When the durable job lost its lease part-way. The keys are left set, so no backfill pass
            would render the rest: only a retry of the job does.
    """
    logger.info("Thumbnail regeneration: deleting all existing thumbnails")

    deleted = 0
    for page in _iter_activity_pages(activity_integration.list_activities_with_thumbnail, db):
        # The page is plain data, so the read ends here: no transaction stays open across the blob deletes.
        db.commit()
        for activity in page:
            platform_jobs.raise_if_lease_lost()
            key = activity.map_thumbnail_path
            if key is None:
                continue
            try:
                storage.delete(activity_thumbnail_constants.THUMBNAIL_STORAGE_AREA, key)
                deleted += 1
            except platform_providers.StorageBackendUnavailableError as err:
                logger.warning(
                    "Thumbnail regeneration: could not delete the existing thumbnail",
                    exc_info=err,
                    extra=core_logger.context(activity_id=activity.id),
                )
    # Clear DB references so the generation pass picks them all up.
    activity_integration.clear_all_thumbnail_keys(db)
    db.commit()

    logger.info("Thumbnail regeneration: deleted thumbnails", extra=core_logger.context(deleted=deleted))


def generate_missing_activity_thumbnails(
    storage: platform_providers.StorageProvider,
    lock: platform_providers.LockProvider,
    clock: platform_providers.ClockProvider,
    db: Session,
    *,
    time_budget: float = activity_thumbnail_constants.BACKFILL_TIME_BUDGET_SECONDS,
) -> None:
    """Generate thumbnails for activities that are missing one, for up to a time budget.

    Takes :data:`BACKFILL_LOCK_NAME` and returns without doing anything when it is held, by a full
    regeneration or another pass: the next request asks again. Renders and stores a thumbnail for each
    activity whose map_thumbnail_path is NULL. A failure on one activity is logged and the pass continues.
    Activities the budget did not reach stay due for the next pass.

    Args:
        storage: The blob-storage provider.
        lock: The coordination lock provider.
        clock: The platform clock, for the due time and the retry time.
        db: Database session.
        time_budget: Seconds after which the pass stops, the thumbnail it is on finished; at least one is rendered.
            So one pass never holds a worker for the whole backlog.
    """
    with lock.try_acquire(BACKFILL_LOCK_NAME) as acquired:
        if not acquired:
            logger.debug("Thumbnail backfill: another pass or a regeneration holds the backfill lock")
            return
        _run_missing_thumbnail_generation(storage, clock.now(), db, time_budget=time_budget)


def clear_references_to_missing_blobs(storage: platform_providers.StorageProvider, db: Session) -> None:
    """Clear thumbnail keys whose stored blob no longer exists.

    Run by the daily sweep, not by the backfill pass, so the whole area is listed once a day rather than
    every pass. A cleared activity is due again, so the next backfill pass renders it. One listing of the
    area answers for every activity, instead of an existence check per activity (a HEAD request each on
    object storage). Only the activity ids are kept, one id per stored thumbnail, rather than the keys. A
    key missing from the listing is confirmed individually before it is cleared: the listing was taken
    before the page was read, so a blob a subscriber stored in between would otherwise look missing.

    Args:
        storage: The blob-storage provider.
        db: Database session.
    """
    existing = {
        activity_id
        for key, _modified in storage.iter_objects(activity_thumbnail_constants.THUMBNAIL_STORAGE_AREA)
        if (activity_id := _activity_id_of_thumbnail_key(key)) is not None
    }
    cleared = 0
    for page in _iter_activity_pages(activity_integration.list_activities_with_thumbnail, db):
        unlisted = [
            activity for activity in page if activity.map_thumbnail_path is not None and activity.id not in existing
        ]
        # The page is plain data, so the read ends here: the existence checks below are storage
        # round trips and must not keep a transaction open.
        db.commit()
        for activity in unlisted:
            key = activity.map_thumbnail_path
            if key is None or storage.exists(activity_thumbnail_constants.THUMBNAIL_STORAGE_AREA, key):
                continue
            # Conditional on the key still being the one read: a subscriber may have stored a
            # fresh thumbnail since, and that one must survive.
            if activity_integration.set_thumbnail_key(activity.id, None, db, expected_key=key):
                cleared += 1
                logger.debug(
                    "Thumbnail scheduler: cleared a thumbnail path whose blob is missing",
                    extra=core_logger.context(activity_id=activity.id),
                )
            db.commit()
    if cleared:
        logger.info(
            "Thumbnail scheduler: cleared thumbnail paths whose blob is missing",
            extra=core_logger.context(count=cleared),
        )


def _run_missing_thumbnail_generation(
    storage: platform_providers.StorageProvider, now: datetime, db: Session, *, time_budget: float | None = None
) -> None:
    """Render the thumbnails that are missing.

    An activity that ends the pass without a thumbnail (no GPS, a skipped or
    failed render) is deferred by :data:`THUMBNAIL_RETRY_DELAY`, so the passes
    in between neither re-read it nor repeat a tile-server round trip for it.

    Args:
        storage: The blob-storage provider.
        now: The current time; activities deferred past it are skipped.
        db: Database session.
        time_budget: Seconds after which the pass stops; ``None`` renders every one. An activity it did not reach
            is neither rendered nor deferred, so the next pass finds it due.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    retry_at = now + THUMBNAIL_RETRY_DELAY
    generated = 0
    candidates = 0
    attempted = 0
    tile_settings: tuple[str, str, str | None] | None = None
    for page in _iter_activities_without_thumbnail(now, db):
        candidates += len(page)
        # Resolved on the first page rather than up front: it reads server
        # settings and decrypts the tile API key, which is wasted work on the
        # usual pass where nothing is missing.
        if tile_settings is None:
            tile_settings = resolve_tile_settings(db)
        tile_url, background_color, api_key = tile_settings

        # Batch-load the routes through the streams service (the ORM stays confined to that
        # package) as an {activity_id: lines} mapping; a multisport activity's is one line per leg.
        routes_by_activity_id = activity_streams_integration.get_routes_for_activities(
            [activity.id for activity in page],
            db,
        )

        unrendered: list[uuid.UUID] = []
        for activity in page:
            if platform_jobs.lease_lost():
                # Returns rather than raises: the activities left have no key, so the next backfill pass renders
                # them, while a retried regeneration would first delete the thumbnails rendered so far.
                logger.warning("Thumbnail scheduler: lease lost; stopping the pass")
                return
            lines = routes_by_activity_id.get(activity.id)

            if not lines:
                unrendered.append(activity.id)
                continue
            if deadline is not None and attempted and time.monotonic() >= deadline:
                break
            attempted += 1

            try:
                key = generate_and_store_thumbnail(
                    activity.id,
                    lines,
                    storage,
                    db,
                    tile_url=tile_url,
                    background_color=background_color,
                    api_key=api_key,
                )
            except (
                core_exceptions.ProcessingError,
                core_exceptions.ServiceUnavailableError,
                platform_providers.StorageBackendUnavailableError,
                SQLAlchemyError,
            ) as err:
                # A render, tile server, storage or database failure on one activity must not stop the rest of the
                # pass; any other error is a bug and propagates.
                db.rollback()
                logger.warning(
                    "Thumbnail scheduler: could not generate a thumbnail",
                    exc_info=err,
                    extra=core_logger.context(activity_id=activity.id),
                )
                key = None

            if key is None:
                unrendered.append(activity.id)
            else:
                generated += 1

        if unrendered:
            activity_integration.defer_thumbnail_attempts(unrendered, retry_at, db)
            db.commit()
        if deadline is not None and attempted and time.monotonic() >= deadline:
            break

    if not candidates:
        logger.debug("Thumbnail scheduler: no activities without thumbnail found")
        return

    logger.info(
        "Thumbnail scheduler pass complete",
        extra=core_logger.context(generated=generated, candidates=candidates),
    )


def _activity_id_of_thumbnail_key(key: str) -> uuid.UUID | None:
    """Return the activity id a ``{id}.webp`` thumbnail key names.

    Only the canonical lowercase UUID layout is recognised; any other key yields ``None``.

    Args:
        key: A storage key in the thumbnail area.

    Returns:
        The activity id, or ``None`` when the key is not a thumbnail key.
    """
    stem, suffix = key.rsplit(".", 1) if "." in key else (key, "")
    if suffix != "webp":
        return None
    try:
        activity_id = uuid.UUID(stem)
    except ValueError:
        return None
    return activity_id if stem == str(activity_id) else None


def sweep_orphaned_thumbnails(storage: platform_providers.StorageProvider) -> int:
    """Delete thumbnail blobs whose activity no longer exists.

    The storage-side net for the cleanup subscriber: a dropped
    ``activity.deleted`` event leaves a blob no row names, so only a scan of the
    area can find it. The lookups run in their own short sessions, so none is
    open during a storage call.

    Args:
        storage: The blob-storage provider.

    Returns:
        The number of blobs deleted.
    """
    return core_blob_sweep.sweep_orphaned_blobs(
        storage,
        activity_thumbnail_constants.THUMBNAIL_STORAGE_AREA,
        activity_integration.filter_existing_activity_ids,
        _activity_id_of_thumbnail_key,
    )
