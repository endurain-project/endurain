"""Event subscribers detecting training thresholds off the ingestion path.

They settle the user when an activity is created, changes sport, is hidden or shown, or is left out of the thresholds or
counted again, when the athlete's entered values change, and when their birthdate changes, which sets the age estimate a
first max heart rate must exceed.

A durable ``*_for_event`` core **raises** so the durable-job runner can retry and eventually dead-letter, and an
``on_*`` bus subscriber **swallows** so a failed detection never breaks activity import. The daily sweep
(``scheduled_jobs.run_detection_sweep``) is the reconciliation net for whatever these miss, and runs at once when the
efforts a bulk import may have lost have been settled.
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
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.events as activity_events
import modules.training.training_load.events as training_load_events
import modules.training.training_threshold_detection.scheduled_jobs as detection_scheduled_jobs
import modules.training.training_threshold_detection.service as detection_service
import modules.training.training_thresholds.events as training_thresholds_events
import modules.users.users.events as users_events

logger = core_logger.get_logger(__name__)

# Stable durable-subscriber id (independent of module path) so job history and dedup survive refactors.
CREATED_SUBSCRIBER_ID = "training_threshold_detection.settle_created"
UPDATED_SUBSCRIBER_ID = "training_threshold_detection.settle_updated"
SPORT_CHANGED_SUBSCRIBER_ID = "training_threshold_detection.settle_sport_changed"
HIDDEN_CHANGED_SUBSCRIBER_ID = "training_threshold_detection.settle_hidden_changed"
THRESHOLD_USE_CHANGED_SUBSCRIBER_ID = "training_threshold_detection.settle_threshold_use_changed"
ENTERED_CHANGED_SUBSCRIBER_ID = "training_threshold_detection.settle_entered_changed"
BODY_PROFILE_SUBSCRIBER_ID = "training_threshold_detection.settle_body_profile_changed"
CATCH_UP_SUBSCRIBER_ID = "training_threshold_detection.catch_up_efforts"


def settle_created_for_event(event: Event) -> None:
    """Settle the detected thresholds of the owner of a created activity; raises on failure.

    Args:
        event: The ``activity.created`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityCreatedPayload, event)
    with core_database.SessionLocal() as db:
        changed = detection_service.settle_user(payload.user_id, db)
    logger.debug(
        "Handled thresholds for created activity",
        extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id, changed=changed),
    )


def settle_updated_for_event(event: Event) -> None:
    """Settle thresholds when an activity's trim window changes; raises on failure.

    Args:
        event: The ``activity.updated`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityUpdatedPayload, event)
    if payload.user_id is None or activity_constants.ROUTE_BOUND_FIELDS.isdisjoint(payload.changed_fields):
        return
    with core_database.SessionLocal() as db:
        changed = detection_service.settle_user(payload.user_id, db)
    logger.debug(
        "Handled thresholds for an activity's changed trim",
        extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id, changed=changed),
    )


def settle_sport_changed_for_event(event: Event) -> None:
    """Settle the detected thresholds of the owner of an activity whose sport changed; raises on failure.

    An event without its owner is left to the daily sweep.

    Args:
        event: The ``activity.sport_changed`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivitySportChangedPayload, event)
    if payload.user_id is None:
        return
    with core_database.SessionLocal() as db:
        changed = detection_service.settle_user(payload.user_id, db)
    logger.debug(
        "Handled thresholds for an activity's changed sport",
        extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id, changed=changed),
    )


def settle_hidden_changed_for_event(event: Event) -> None:
    """Settle the detected thresholds of the owner of an activity that was hidden or shown; raises on failure.

    Args:
        event: The ``activity.hidden_changed`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityHiddenChangedPayload, event)
    with core_database.SessionLocal() as db:
        changed = detection_service.settle_user(payload.user_id, db)
    logger.debug(
        "Handled thresholds for a hidden or shown activity",
        extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id, changed=changed),
    )


def settle_threshold_use_changed_for_event(event: Event) -> None:
    """Settle the detected thresholds of the owner of an activity left out of them or counted again; raises on failure.

    Args:
        event: The ``activity.threshold_use_changed`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityThresholdUseChangedPayload, event)
    with core_database.SessionLocal() as db:
        changed = detection_service.settle_user(payload.user_id, db)
    logger.debug(
        "Handled thresholds for an activity's changed threshold use",
        extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id, changed=changed),
    )


def settle_entered_changed_for_event(event: Event) -> None:
    """Settle the detected thresholds of a user whose entered threshold values changed; raises on failure.

    Args:
        event: The ``training_thresholds.entered_changed`` event.
    """
    payload = platform_event_versioning.parse_payload(training_thresholds_events.EnteredThresholdsChangedPayload, event)
    with core_database.SessionLocal() as db:
        changed = detection_service.settle_user(payload.user_id, db)
    logger.debug(
        "Handled thresholds for changed entered values",
        extra=core_logger.context(user_id=payload.user_id, changed=changed),
    )


def settle_body_profile_changed_for_event(event: Event) -> None:
    """Settle the detected thresholds of a user whose birthdate or gender changed; raises on failure.

    With no value in force, a max heart rate is detected only above the age estimate, which the birthdate sets.

    Args:
        event: The ``users.body_profile_changed`` event.
    """
    payload = platform_event_versioning.parse_payload(users_events.BodyProfileChangedPayload, event)
    with core_database.SessionLocal() as db:
        changed = detection_service.settle_user(payload.user_id, db)
    logger.debug(
        "Handled thresholds for a changed birthdate or gender",
        extra=core_logger.context(user_id=payload.user_id, changed=changed),
    )


def catch_up_efforts_for_event(event: Event) -> None:
    """Run the detection sweep once the efforts a bulk import may have lost are settled; raises on failure.

    Args:
        event: The ``training_load.efforts_caught_up`` event.
    """
    platform_event_versioning.parse_payload(training_load_events.EffortsCaughtUpPayload, event)
    core_scheduler.run_locked_job(
        detection_scheduled_jobs.SWEEP_LOCK_NAME, detection_scheduled_jobs.run_detection_sweep
    )
    logger.debug("Handled the caught-up training efforts for threshold detection")


def _schedule_sweep_on_bus(event: Event) -> None:
    """Queue the detection sweep on the scheduler, so the subscriber pool does not hold it for as long as it takes.

    Args:
        event: The ``training_load.efforts_caught_up`` event.
    """
    platform_event_versioning.parse_payload(training_load_events.EffortsCaughtUpPayload, event)
    detection_scheduled_jobs.schedule_detection_sweep()


# Bus subscribers: swallow any error so a failed detection never breaks the write that published the event; the sweep
# settles what they miss.
on_activity_created_settle_thresholds = best_effort(settle_created_for_event)
on_activity_updated_settle_thresholds = best_effort(settle_updated_for_event)
on_activity_sport_changed_settle_thresholds = best_effort(settle_sport_changed_for_event)
on_activity_hidden_changed_settle_thresholds = best_effort(settle_hidden_changed_for_event)
on_activity_threshold_use_changed_settle_thresholds = best_effort(settle_threshold_use_changed_for_event)
on_entered_thresholds_changed_settle_thresholds = best_effort(settle_entered_changed_for_event)
on_body_profile_changed_settle_thresholds = best_effort(settle_body_profile_changed_for_event)
on_efforts_caught_up_sweep = best_effort(_schedule_sweep_on_bus)


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register the threshold detection subscribers on the event bus.

    Args:
        events: The event-bus provider to subscribe on.
    """
    events.subscribe(activity_events.ACTIVITY_CREATED, on_activity_created_settle_thresholds)
    events.subscribe(activity_events.ACTIVITY_UPDATED, on_activity_updated_settle_thresholds)
    events.subscribe(activity_events.ACTIVITY_SPORT_CHANGED, on_activity_sport_changed_settle_thresholds)
    events.subscribe(activity_events.ACTIVITY_HIDDEN_CHANGED, on_activity_hidden_changed_settle_thresholds)
    events.subscribe(
        activity_events.ACTIVITY_THRESHOLD_USE_CHANGED, on_activity_threshold_use_changed_settle_thresholds
    )
    events.subscribe(
        training_thresholds_events.TRAINING_THRESHOLDS_ENTERED_CHANGED, on_entered_thresholds_changed_settle_thresholds
    )
    events.subscribe(users_events.USERS_BODY_PROFILE_CHANGED, on_body_profile_changed_settle_thresholds)
    events.subscribe(training_load_events.TRAINING_LOAD_EFFORTS_CAUGHT_UP, on_efforts_caught_up_sweep)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the threshold detection handlers as durable job subscribers.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    registry.register(activity_events.ACTIVITY_CREATED, CREATED_SUBSCRIBER_ID, settle_created_for_event)
    registry.register(activity_events.ACTIVITY_UPDATED, UPDATED_SUBSCRIBER_ID, settle_updated_for_event)
    registry.register(
        activity_events.ACTIVITY_SPORT_CHANGED, SPORT_CHANGED_SUBSCRIBER_ID, settle_sport_changed_for_event
    )
    registry.register(
        activity_events.ACTIVITY_HIDDEN_CHANGED, HIDDEN_CHANGED_SUBSCRIBER_ID, settle_hidden_changed_for_event
    )
    registry.register(
        activity_events.ACTIVITY_THRESHOLD_USE_CHANGED,
        THRESHOLD_USE_CHANGED_SUBSCRIBER_ID,
        settle_threshold_use_changed_for_event,
    )
    registry.register(
        training_thresholds_events.TRAINING_THRESHOLDS_ENTERED_CHANGED,
        ENTERED_CHANGED_SUBSCRIBER_ID,
        settle_entered_changed_for_event,
    )
    registry.register(
        users_events.USERS_BODY_PROFILE_CHANGED, BODY_PROFILE_SUBSCRIBER_ID, settle_body_profile_changed_for_event
    )
    registry.register(
        training_load_events.TRAINING_LOAD_EFFORTS_CAUGHT_UP,
        CATCH_UP_SUBSCRIBER_ID,
        catch_up_efforts_for_event,
        queue=core_job_queues.ENRICHMENT,
    )
