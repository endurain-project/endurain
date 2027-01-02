"""Event subscribers wiring the thumbnail subsystem to activity lifecycle events.

Registered once at startup (before the event bus starts). In the ``local``
profile the in-process bus runs these inline, synchronously, before the
producing request returns — behaviourally identical to inline generation; in a
``distributed`` profile a Redis-Streams consumer runs them later, at-least-once,
against object storage.

Two shapes of handler live here. The ``*_for_event`` cores **raise** on failure
so the durable-job runner can retry and eventually dead-letter them (used when
durable jobs are enabled). The ``on_*`` bus subscribers wrap those cores and
**swallow** errors so a thumbnail failure never breaks activity import or
deletion (used on the best-effort bus path). Either way the scheduled backfill
(requested through :func:`service.request_missing_thumbnail_backfill`) is the safety net for a create or a re-render
that never ran, and runs at once when a bulk import ends.
"""

import jasil.event_versioning as platform_event_versioning
import jasil.runtime as platform_runtime
from jasil.events import Event
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider
from jasil.subscribers import best_effort

import core.database as core_database
import core.job_queues as core_job_queues
import core.logger as core_logger
import core.scheduler as core_scheduler
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.events as activity_events
import modules.activities.activity_ingestion.events as activity_ingestion_events
import modules.activities.activity_thumbnail.events as activity_thumbnail_events
import modules.activities.activity_thumbnail.scheduled_jobs as activity_thumbnail_scheduled_jobs
import modules.activities.activity_thumbnail.service as activity_thumbnail_service
import modules.server_settings.events as server_settings_events
import modules.websocket.constants as websocket_constants
import modules.websocket.integration_service as websocket_integration

logger = core_logger.get_logger(__name__)

# Stable durable-subscriber ids (independent of module path) so job history and
# dedup survive refactors.
THUMBNAIL_GENERATE_SUBSCRIBER_ID = "activity_thumbnail.generate"
THUMBNAIL_RERENDER_SUBSCRIBER_ID = "activity_thumbnail.rerender"
THUMBNAIL_CLEANUP_SUBSCRIBER_ID = "activity_thumbnail.cleanup"
THUMBNAIL_SETTINGS_CHANGED_SUBSCRIBER_ID = "activity_thumbnail.settings_changed"
THUMBNAIL_BACKFILL_SUBSCRIBER_ID = "activity_thumbnail.backfill"
THUMBNAIL_SPORT_CHANGED_SUBSCRIBER_ID = "activity_thumbnail.sport_changed"
THUMBNAIL_CATCH_UP_SUBSCRIBER_ID = "activity_thumbnail.catch_up_bulk_import"


def generate_activity_thumbnail_for_event(event: Event) -> None:
    """Generate a map thumbnail for a newly created activity; raises on failure.

    The durable-job handler for ``activity.created``: any error propagates so the
    runner retries and eventually dead-letters the job. No-ops for activities
    without at least two GPS waypoints (non-GPS activities cost nothing).

    Args:
        event: The ``activity.created`` event (payload
            ``{"activity_id": uuid, "user_id": "<uuid>"}``).
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityCreatedPayload, event)
    storage = platform_runtime.get_active_platform().storage
    with core_database.SessionLocal() as db:
        outcome = activity_thumbnail_service.generate_thumbnail_for_activity(
            payload.activity_id, payload.user_id, storage, db
        )
    logger.debug(
        "Handled activity.created for thumbnails",
        extra=core_logger.context(activity_id=payload.activity_id, stored=outcome.stored),
    )


# Bus subscriber: generates a map thumbnail, swallowing any error so a thumbnail
# failure never breaks activity import (the hourly backfill regenerates any missed).
on_activity_created_generate_thumbnail = best_effort(generate_activity_thumbnail_for_event)


def rerender_activity_thumbnail_for_event(event: Event) -> None:
    """Render an activity's map again after its route moved; raises on failure.

    The durable-job handler for the ``activity.updated`` an operation writes when it changes which stretch of the
    recording an activity is made of. Such an operation has already dropped the thumbnail of the route the activity no
    longer keeps, so this renders one of the route it does keep. An activity that still holds a key is skipped, which
    is what lets an edit that moves no route cost nothing; an edit whose window keeps the same measured route keeps the
    render it has, and one with nothing to render stays due for the backfill.

    Args:
        event: The ``activity.updated`` event (payload ``{"activity_id": uuid, "user_id": "<uuid>",
            "changed_fields": [name]``).
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityUpdatedPayload, event)
    if not activity_constants.ROUTE_BOUND_FIELDS.intersection(payload.changed_fields):
        logger.debug(
            "Skipping thumbnail render: the update moved no route",
            extra=core_logger.context(activity_id=payload.activity_id, changed_fields=payload.changed_fields),
        )
        return
    storage = platform_runtime.get_active_platform().storage
    with core_database.SessionLocal() as db:
        outcome = activity_thumbnail_service.generate_thumbnail_for_activity(
            payload.activity_id, payload.user_id, storage, db
        )
    logger.debug(
        "Handled activity.updated for thumbnails",
        extra=core_logger.context(activity_id=payload.activity_id, stored=outcome.stored),
    )
    # Only a fresh render makes the owner's cached map stale: a kept key (or a route with nothing to draw)
    # left the URL and the image as they were, so there is nothing to announce. The hint carries the activity
    # so the client refetches it and picks up the render's new cache-busted URL. An event that names no owner
    # has no one to announce to, and the render it asked for is already stored either way.
    if outcome.stored and payload.user_id is not None:
        websocket_integration.push_to_user(
            payload.user_id,
            {
                "message": websocket_constants.ACTIVITY_THUMBNAIL_CHANGED_MESSAGE,
                "activity_id": str(payload.activity_id),
            },
        )


# Bus subscriber: renders the moved route, swallowing any error so a thumbnail failure never breaks the write that
# moved it (the hourly backfill renders any activity left without one).
on_activity_updated_rerender_thumbnail = best_effort(rerender_activity_thumbnail_for_event)


def cleanup_activity_thumbnail_for_event(event: Event) -> None:
    """Delete a deleted activity's stored thumbnail; raises on failure.

    The durable-job handler for ``activity.deleted``: errors propagate so the
    runner retries. The storage key is derived from the activity ID, so the
    already-deleted row is not needed, and the delete is idempotent (safe when no
    thumbnail ever existed).

    Args:
        event: The ``activity.deleted`` event (payload ``{"activity_id": uuid}``).
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityDeletedPayload, event)
    storage = platform_runtime.get_active_platform().storage
    activity_thumbnail_service.delete_activity_thumbnail(payload.activity_id, storage)
    logger.debug(
        "Deleted thumbnail for deleted activity",
        extra=core_logger.context(activity_id=payload.activity_id),
    )


# Bus subscriber: deletes a deleted activity's thumbnail, swallowing any error so
# a cleanup failure never breaks activity deletion.
on_activity_deleted_cleanup_thumbnail = best_effort(cleanup_activity_thumbnail_for_event)


def rerender_thumbnails_for_sport_change_event(event: Event) -> None:
    """Draw the thumbnail of an activity whose sport changed again, and its multisport activity's; raises on failure.

    The durable-job handler for ``activity.sport_changed``: errors propagate so the runner retries. Each thumbnail
    is rendered from the current route and replaces the stored one in place; the multisport activity's is drawn
    again because it draws this leg in its sport's colour.

    Args:
        event: The ``activity.sport_changed`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivitySportChangedPayload, event)
    storage = platform_runtime.get_active_platform().storage
    rendered_activity_ids = []
    with core_database.SessionLocal() as db:
        for activity_id in (payload.activity_id, payload.parent_activity_id):
            if (
                activity_id is not None
                and activity_thumbnail_service.render_thumbnail(activity_id, payload.user_id, storage, db) is not None
            ):
                rendered_activity_ids.append(activity_id)
    if payload.user_id is not None:
        for activity_id in rendered_activity_ids:
            websocket_integration.push_to_user(
                payload.user_id,
                {
                    "message": websocket_constants.ACTIVITY_THUMBNAIL_CHANGED_MESSAGE,
                    "activity_id": str(activity_id),
                },
            )
    logger.debug(
        "Handled activity.sport_changed for thumbnails",
        extra=core_logger.context(activity_id=payload.activity_id, parent_activity_id=payload.parent_activity_id),
    )


# Bus subscriber: swallows any error so a failed re-render never breaks the edit; the previous thumbnail stays.
on_activity_sport_changed_rerender = best_effort(rerender_thumbnails_for_sport_change_event)


def _schedule_thumbnail_regeneration() -> None:
    """Run a delete-and-regenerate pass over every thumbnail, off the request path.

    Queued on the scheduler when this process runs one. A dedicated worker
    (``APP_ROLE=worker``) does not: a one-shot queued there is accepted and never
    runs. There the handler is already on a worker thread, so the pass runs inline.
    """
    if core_scheduler.scheduler.running:
        activity_thumbnail_scheduled_jobs.schedule_full_thumbnail_regeneration()
        return
    # The job runner renews the lease while this runs and the backfill lock keeps
    # a requeued copy from repeating the delete phase; a pass past
    # ``jobs.max_runtime_seconds`` stops at its next lease check: retried while it
    # is deleting, left to the hourly backfill once it is rendering.
    logger.debug("Thumbnail regeneration: no scheduler in this process; running it inline")
    activity_thumbnail_scheduled_jobs.regenerate_all_thumbnails()


def regenerate_thumbnails_for_tile_settings_event(event: Event) -> None:
    """Queue thumbnail regeneration when changed settings request it.

    Args:
        event: The settings-changed event.
    """
    payload = platform_event_versioning.parse_payload(server_settings_events.TileSettingsChangedPayload, event)
    if not payload.regenerate_thumbnails:
        logger.debug(
            "Skipping thumbnail regeneration for tile settings change",
            extra=core_logger.context(changed_fields=payload.changed_fields),
        )
        return
    _schedule_thumbnail_regeneration()
    logger.debug(
        "Queued thumbnail regeneration for tile settings change",
        extra=core_logger.context(changed_fields=payload.changed_fields),
    )


on_tile_settings_changed_regenerate = best_effort(regenerate_thumbnails_for_tile_settings_event)


def _backfill_missing_thumbnails() -> None:
    """Run one backfill pass, unless one is running: in this process here, on another replica by the backfill lock."""
    platform = platform_runtime.get_active_platform()
    with core_scheduler.sole_run(activity_thumbnail_service.BACKFILL_LOCK_NAME) as alone:
        if not alone:
            logger.debug("Thumbnail backfill: this process is already running a pass")
            return
        with core_database.SessionLocal() as db:
            activity_thumbnail_service.generate_missing_activity_thumbnails(
                platform.storage, platform.lock, platform.clock, db
            )


def backfill_thumbnails_for_event(event: Event) -> None:
    """Render the missing thumbnails, for up to the per-pass time budget; raises on failure.

    The durable-job handler for ``activity_thumbnail.backfill_requested``, on the enrichment queue. A pass
    that finds the backfill lock held, by a full regeneration or another pass, does nothing: the next
    request asks again.

    Args:
        event: The ``activity_thumbnail.backfill_requested`` event.
    """
    platform_event_versioning.parse_payload(activity_thumbnail_events.ThumbnailBackfillRequestedPayload, event)
    _backfill_missing_thumbnails()
    logger.debug("Handled thumbnail backfill request")


# Bus subscriber for the non-durable profile: swallows any error, as the next hourly request repeats the pass.
on_backfill_requested = best_effort(backfill_thumbnails_for_event)


def catch_up_bulk_import_for_event(event: Event) -> None:
    """Render the thumbnails a finished bulk import may have lost; raises on failure.

    A backfill pass on both profiles: network work, so on the enrichment pool or queue, behind the renders already
    waiting there, which then are not rendered twice or beside each other.

    Args:
        event: The ``activity.bulk_import_finished`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_ingestion_events.BulkImportFinishedPayload, event)
    if not payload.files_imported:
        logger.debug("Skipped the thumbnail catch-up of a bulk import that added nothing")
        return
    _backfill_missing_thumbnails()
    logger.debug("Handled the end of a bulk import for thumbnails")


on_bulk_import_finished_catch_up = best_effort(catch_up_bulk_import_for_event)


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register the thumbnail subscribers that do no network work.

    Called once at startup before the event bus is started.

    Args:
        events: The event-bus provider to subscribe on.
    """
    events.subscribe(activity_events.ACTIVITY_DELETED, on_activity_deleted_cleanup_thumbnail)


def register_enrichment_bus_subscribers(events: EventBusProvider) -> None:
    """Register the thumbnail subscribers that render maps, which wait on the tile server.

    Called once at startup before the event bus is started.

    Args:
        events: The event-bus provider to subscribe on.
    """
    events.subscribe(activity_events.ACTIVITY_CREATED, on_activity_created_generate_thumbnail)
    events.subscribe(activity_events.ACTIVITY_UPDATED, on_activity_updated_rerender_thumbnail)
    events.subscribe(activity_events.ACTIVITY_SPORT_CHANGED, on_activity_sport_changed_rerender)
    events.subscribe(server_settings_events.TILE_SETTINGS_CHANGED, on_tile_settings_changed_regenerate)
    events.subscribe(activity_thumbnail_events.THUMBNAIL_BACKFILL_REQUESTED, on_backfill_requested)
    events.subscribe(activity_ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED, on_bulk_import_finished_catch_up)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the thumbnail handlers as durable job subscribers.

    Used when durable jobs are enabled: the outbox relay fans ``activity.created``
    / ``activity.deleted`` out into jobs keyed by these subscriber ids, and the
    worker resolves them back to the raising ``*_for_event`` cores (so failures
    are retried and eventually dead-lettered).

    Args:
        registry: The durable-subscriber registry to register on.
    """
    registry.register(
        activity_events.ACTIVITY_CREATED,
        THUMBNAIL_GENERATE_SUBSCRIBER_ID,
        generate_activity_thumbnail_for_event,
        queue=core_job_queues.ENRICHMENT,
    )
    registry.register(
        activity_events.ACTIVITY_UPDATED,
        THUMBNAIL_RERENDER_SUBSCRIBER_ID,
        rerender_activity_thumbnail_for_event,
        queue=core_job_queues.ENRICHMENT,
    )
    registry.register(
        activity_events.ACTIVITY_DELETED,
        THUMBNAIL_CLEANUP_SUBSCRIBER_ID,
        cleanup_activity_thumbnail_for_event,
    )
    registry.register(
        activity_events.ACTIVITY_SPORT_CHANGED,
        THUMBNAIL_SPORT_CHANGED_SUBSCRIBER_ID,
        rerender_thumbnails_for_sport_change_event,
        queue=core_job_queues.ENRICHMENT,
    )
    registry.register(
        server_settings_events.TILE_SETTINGS_CHANGED,
        THUMBNAIL_SETTINGS_CHANGED_SUBSCRIBER_ID,
        regenerate_thumbnails_for_tile_settings_event,
        queue=core_job_queues.ENRICHMENT,
    )
    registry.register(
        activity_thumbnail_events.THUMBNAIL_BACKFILL_REQUESTED,
        THUMBNAIL_BACKFILL_SUBSCRIBER_ID,
        backfill_thumbnails_for_event,
        queue=core_job_queues.ENRICHMENT,
    )
    registry.register(
        activity_ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED,
        THUMBNAIL_CATCH_UP_SUBSCRIBER_ID,
        catch_up_bulk_import_for_event,
        queue=core_job_queues.ENRICHMENT,
    )
