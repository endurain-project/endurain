"""Event subscribers settling activity calories off the ingestion path.

A durable ``*_for_event`` core **raises** so the durable-job runner can retry and eventually dead-letter, and an
``on_*`` bus subscriber **swallows** so a failed estimate never breaks activity import. The daily sweep
(``scheduled_jobs.run_calorie_sweep``) is the reconciliation net for whatever these miss, and runs at once when a bulk
import ends.
"""

import jasil.event_versioning as platform_event_versioning
from jasil.events import Event
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider
from jasil.subscribers import best_effort

import core.database as core_database
import core.job_queues as core_job_queues
import core.logger as core_logger
import core.scheduler as core_scheduler
import modules.activities.activity.events as activity_events
import modules.activities.activity_calories.scheduled_jobs as activity_calories_scheduled_jobs
import modules.activities.activity_calories.service as activity_calories_service
import modules.activities.activity_ingestion.events as activity_ingestion_events
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.events as health_data_sources_events
import modules.health.health_weight.events as health_weight_events
import modules.users.users.events as users_events

logger = core_logger.get_logger(__name__)

# Stable durable-subscriber id (independent of module path) so job history and dedup survive refactors.
CREATED_SUBSCRIBER_ID = "activity_calories.settle_created"
UPDATED_SUBSCRIBER_ID = "activity_calories.settle_updated"
BODY_PROFILE_SUBSCRIBER_ID = "activity_calories.settle_body_profile_changed"
WEIGHT_SUBSCRIBER_ID = "activity_calories.settle_weight_changed"
WEIGHT_PRIORITY_SUBSCRIBER_ID = "activity_calories.settle_weight_priority_changed"
CATCH_UP_SUBSCRIBER_ID = "activity_calories.catch_up_bulk_import"

#: The activity columns whose change moves an estimate: the active time and the sport it is made from, and the start
#: whose day decides the owner's weight.
_SETTLED_BY_UPDATE = frozenset({"total_timer_time", "start_time", "activity_type"})


def settle_created_activity_for_event(event: Event) -> None:
    """Settle a created activity's calories and those of the multisport activity it is a leg of; raises on failure.

    Args:
        event: The ``activity.created`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityCreatedPayload, event)
    with core_database.SessionLocal() as db:
        activity_calories_service.settle_activity(payload.activity_id, payload.user_id, payload.parent_activity_id, db)
    logger.debug(
        "Handled calories for created activity",
        extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id),
    )


def settle_updated_activity_for_event(event: Event) -> None:
    """Settle an updated activity's calories when its active time, its start or its sport changed; raises on failure.

    The active time and the sport are what an estimate is made from and the start's day decides the weight it uses.
    Any other change leaves the calories as they are, and recorded calories are never replaced. The activity is settled
    as one that is no leg: a client's edit of the active time or the start of a leg is refused, and a leg's sport change
    leaves its multisport activity's calories to the daily sweep, which adds them up.

    Args:
        event: The ``activity.updated`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityUpdatedPayload, event)
    if payload.user_id is None or not _SETTLED_BY_UPDATE.intersection(payload.changed_fields):
        return
    with core_database.SessionLocal() as db:
        activity_calories_service.settle_activity(payload.activity_id, payload.user_id, None, db)
    logger.debug(
        "Handled calories for updated activity",
        extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id),
    )


def settle_body_profile_change_for_event(event: Event) -> None:
    """Settle the calories of every activity of a user whose birthdate or gender changed; raises on failure.

    Args:
        event: The ``users.body_profile_changed`` event.
    """
    payload = platform_event_versioning.parse_payload(users_events.BodyProfileChangedPayload, event)
    with core_database.SessionLocal() as db:
        changed = activity_calories_service.settle_user(payload.user_id, db)
    logger.debug(
        "Handled calories for a changed birthdate or gender",
        extra=core_logger.context(user_id=payload.user_id, changed=changed),
    )


def settle_weight_change_for_event(event: Event) -> None:
    """Settle the calories of the activities whose weight a change to the owner's weight records moved; raises.

    Args:
        event: The ``health_weight.changed`` event.
    """
    payload = platform_event_versioning.parse_payload(health_weight_events.WeightChangedPayload, event)
    with core_database.SessionLocal() as db:
        changed = activity_calories_service.settle_after_weight_change(payload.user_id, payload.dates, db)
    logger.debug(
        "Handled calories for a changed weight", extra=core_logger.context(user_id=payload.user_id, changed=changed)
    )


def settle_weight_priority_change_for_event(event: Event) -> None:
    """Settle the calories of every activity of a user who reordered their sources of weights; raises on failure.

    Another order may pick another weight for any past day. An order for another metric changes no weight. The daily
    calorie sweep is the net for an event this misses.

    Args:
        event: The ``health_data_sources.priority_changed`` event.
    """
    payload = platform_event_versioning.parse_payload(health_data_sources_events.PriorityChangedPayload, event)
    if payload.metric is not health_data_sources_constants.HealthMetric.WEIGHT:
        return
    with core_database.SessionLocal() as db:
        changed = activity_calories_service.settle_user(payload.user_id, db)
    logger.debug(
        "Handled calories for another order of the weight sources",
        extra=core_logger.context(user_id=payload.user_id, changed=changed),
    )


def catch_up_bulk_import_for_event(event: Event) -> None:
    """Settle the calories a finished bulk import may have lost; raises on failure.

    Args:
        event: The ``activity.bulk_import_finished`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_ingestion_events.BulkImportFinishedPayload, event)
    if not payload.files_imported:
        logger.debug("Skipped the calorie catch-up of a bulk import that added nothing")
        return
    core_scheduler.run_locked_job(
        activity_calories_scheduled_jobs.SWEEP_LOCK_NAME, activity_calories_scheduled_jobs.run_calorie_sweep
    )
    logger.debug("Handled the end of a bulk import for calories")


def _schedule_catch_up_on_bus(event: Event) -> None:
    """Queue the calorie sweep on the scheduler, so the subscriber pool does not hold it for as long as it takes.

    Args:
        event: The ``activity.bulk_import_finished`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_ingestion_events.BulkImportFinishedPayload, event)
    if not payload.files_imported:
        logger.debug("Skipped the calorie catch-up of a bulk import that added nothing")
        return
    activity_calories_scheduled_jobs.schedule_calorie_sweep()


# Bus subscribers: swallow any error so a failed estimate never breaks the write that published the event; the sweep
# settles what they miss.
on_activity_created_settle_calories = best_effort(settle_created_activity_for_event)
on_activity_updated_settle_calories = best_effort(settle_updated_activity_for_event)
on_body_profile_changed_settle_calories = best_effort(settle_body_profile_change_for_event)
on_weight_changed_settle_calories = best_effort(settle_weight_change_for_event)
on_weight_priority_changed_settle_calories = best_effort(settle_weight_priority_change_for_event)
on_bulk_import_finished_catch_up = best_effort(_schedule_catch_up_on_bus)


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register the calorie subscribers on the event bus.

    Args:
        events: The event-bus provider to subscribe on.
    """
    events.subscribe(activity_events.ACTIVITY_CREATED, on_activity_created_settle_calories)
    events.subscribe(activity_events.ACTIVITY_UPDATED, on_activity_updated_settle_calories)
    events.subscribe(users_events.USERS_BODY_PROFILE_CHANGED, on_body_profile_changed_settle_calories)
    events.subscribe(health_weight_events.HEALTH_WEIGHT_CHANGED, on_weight_changed_settle_calories)
    events.subscribe(
        health_data_sources_events.HEALTH_DATA_SOURCE_PRIORITY_CHANGED, on_weight_priority_changed_settle_calories
    )
    events.subscribe(activity_ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED, on_bulk_import_finished_catch_up)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the calorie handlers as durable job subscribers.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    registry.register(activity_events.ACTIVITY_CREATED, CREATED_SUBSCRIBER_ID, settle_created_activity_for_event)
    registry.register(activity_events.ACTIVITY_UPDATED, UPDATED_SUBSCRIBER_ID, settle_updated_activity_for_event)
    registry.register(
        users_events.USERS_BODY_PROFILE_CHANGED, BODY_PROFILE_SUBSCRIBER_ID, settle_body_profile_change_for_event
    )
    registry.register(health_weight_events.HEALTH_WEIGHT_CHANGED, WEIGHT_SUBSCRIBER_ID, settle_weight_change_for_event)
    registry.register(
        health_data_sources_events.HEALTH_DATA_SOURCE_PRIORITY_CHANGED,
        WEIGHT_PRIORITY_SUBSCRIBER_ID,
        settle_weight_priority_change_for_event,
    )
    registry.register(
        activity_ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED,
        CATCH_UP_SUBSCRIBER_ID,
        catch_up_bulk_import_for_event,
        queue=core_job_queues.ENRICHMENT,
    )
