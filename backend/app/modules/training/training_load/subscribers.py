"""Event subscribers settling an activity's training effort and recomputing the stored daily loads off the request path.

An activity created, or one whose analysis was applied, gets its effort settled. Every change of what the loads read
then recomputes the owner's stored daily loads: an activity created, updated in a column a load reads or deleted, the
entered or detected thresholds, a night's sleep, the order of the sleep sources, the body profile and the training load
settings. A settle and a settings write request the recompute in their own transaction; any other change is requested
here.

A durable ``*_for_event`` core **raises** so the durable-job runner can retry and eventually dead-letter, and an
``on_*`` bus subscriber **swallows** so a failed settle or recompute never breaks activity import. The hourly sweeps
are the reconciliation nets for whatever these miss: ``scheduled_jobs.run_effort_sweep`` for the efforts and
``scheduled_jobs.run_load_sweep`` for the daily loads. The end of a bulk import runs both at once.
"""

import uuid

import jasil.event_versioning as platform_event_versioning
import jasil.runtime as platform_runtime
from jasil.events import Event
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider
from jasil.subscribers import best_effort

import core.database as core_database
import core.job_queues as core_job_queues
import core.logger as core_logger
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.events as activity_events
import modules.activities.activity_ingestion.events as activity_ingestion_events
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.events as health_data_sources_events
import modules.health.health_sleep.events as health_sleep_events
import modules.training.training_load.constants as training_load_constants
import modules.training.training_load.events as training_load_events
import modules.training.training_load.recompute_claim_store as training_load_recompute_claim_store
import modules.training.training_load.scheduled_jobs as training_load_scheduled_jobs
import modules.training.training_load.service as training_load_service
import modules.training.training_thresholds.events as training_thresholds_events
import modules.users.users.events as users_events

logger = core_logger.get_logger(__name__)

# Stable durable-subscriber ids (independent of module path) so job history and dedup survive refactors.
CREATED_SUBSCRIBER_ID = "training_load.settle_effort_created"
UPDATED_SUBSCRIBER_ID = "training_load.settle_effort_updated"
DELETED_SUBSCRIBER_ID = "training_load.recompute_activity_deleted"
ENTERED_THRESHOLDS_SUBSCRIBER_ID = "training_load.recompute_entered_thresholds_changed"
DETECTED_THRESHOLDS_SUBSCRIBER_ID = "training_load.recompute_detected_thresholds_changed"
SLEEP_SUBSCRIBER_ID = "training_load.recompute_sleep_changed"
SLEEP_PRIORITY_SUBSCRIBER_ID = "training_load.recompute_sleep_priority_changed"
BODY_PROFILE_SUBSCRIBER_ID = "training_load.recompute_body_profile_changed"
SETTINGS_SUBSCRIBER_ID = "training_load.recompute_settings_changed"
CATCH_UP_SUBSCRIBER_ID = "training_load.catch_up_bulk_import"

#: The durable subscribers whose lost work the scheduled load net repairs: the ones that only recompute the loads.
RECOMPUTE_SUBSCRIBER_IDS = (
    DELETED_SUBSCRIBER_ID,
    ENTERED_THRESHOLDS_SUBSCRIBER_ID,
    DETECTED_THRESHOLDS_SUBSCRIBER_ID,
    SLEEP_SUBSCRIBER_ID,
    SLEEP_PRIORITY_SUBSCRIBER_ID,
    BODY_PROFILE_SUBSCRIBER_ID,
    SETTINGS_SUBSCRIBER_ID,
)


def _claims() -> training_load_recompute_claim_store.RecomputeClaimStore:
    return training_load_recompute_claim_store.RecomputeClaimStore(platform_runtime.get_active_platform().state)


def _recompute(user_id: uuid.UUID, *, request: bool) -> None:
    """Recompute a user's stored daily loads in a session of its own, after requesting it when asked to.

    Args:
        user_id: The user.
        request: Whether to request the recompute first; False when the change requested it in its own transaction.
    """
    with core_database.SessionLocal() as db:
        if request:
            training_load_service.request_recompute(user_id, db)
        training_load_service.recompute(user_id, _claims(), db)


def settle_created_effort_for_event(event: Event) -> None:
    """Settle the training effort of a created activity and recompute the owner's daily loads; raises on failure.

    Args:
        event: The ``activity.created`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityCreatedPayload, event)
    with core_database.SessionLocal() as db:
        training_load_service.settle_effort(payload.activity_id, db)
        training_load_service.recompute(payload.user_id, _claims(), db)
    logger.debug(
        "Handled training effort for created activity",
        extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id),
    )


def settle_updated_effort_for_event(event: Event) -> None:
    """Settle the effort of an activity whose analysis was applied, and recompute the owner's loads; raises on failure.

    An update that writes neither ``analysis_version`` nor a trim bound leaves the samples as they were, so it changes
    no effort; one that writes a column a load reads (``ACTIVITY_LOAD_FIELDS``) recomputes the owner's daily loads all
    the same.

    Args:
        event: The ``activity.updated`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityUpdatedPayload, event)
    if payload.user_id is None:
        return
    changed = set(payload.changed_fields)
    settles_effort = bool({"analysis_version", *activity_constants.ROUTE_BOUND_FIELDS} & changed)
    if training_load_constants.ACTIVITY_LOAD_FIELDS.isdisjoint(changed) and not settles_effort:
        return
    if not settles_effort:
        _recompute(payload.user_id, request=True)
        logger.debug(
            "Recomputed the daily training loads for an updated activity",
            extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id),
        )
        return
    with core_database.SessionLocal() as db:
        training_load_service.settle_effort(payload.activity_id, db)
        training_load_service.recompute(payload.user_id, _claims(), db)
    logger.debug(
        "Handled training effort for updated activity",
        extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id),
    )


def recompute_deleted_for_event(event: Event) -> None:
    """Recompute the daily loads of the owner of a deleted activity; raises on failure.

    Args:
        event: The ``activity.deleted`` event; one that names no owner is left to the scheduled net.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityDeletedPayload, event)
    if payload.user_id is None:
        return
    _recompute(payload.user_id, request=True)
    logger.debug(
        "Recomputed the daily training loads for a deleted activity",
        extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id),
    )


def recompute_entered_thresholds_for_event(event: Event) -> None:
    """Recompute the daily loads of a user whose entered thresholds changed; raises on failure.

    Args:
        event: The ``training_thresholds.entered_changed`` event.
    """
    payload = platform_event_versioning.parse_payload(training_thresholds_events.EnteredThresholdsChangedPayload, event)
    _recompute(payload.user_id, request=True)
    logger.debug(
        "Recomputed the daily training loads for a entered thresholds change",
        extra=core_logger.context(user_id=payload.user_id),
    )


def recompute_detected_thresholds_for_event(event: Event) -> None:
    """Recompute the daily loads of a user whose detected thresholds changed; raises on failure.

    Args:
        event: The ``training_thresholds.detected_changed`` event.
    """
    payload = platform_event_versioning.parse_payload(
        training_thresholds_events.DetectedThresholdsChangedPayload, event
    )
    _recompute(payload.user_id, request=True)
    logger.debug(
        "Recomputed the daily training loads for a detected thresholds change",
        extra=core_logger.context(user_id=payload.user_id),
    )


def recompute_sleep_for_event(event: Event) -> None:
    """Recompute the daily loads of a user whose sleep changed, which sets their resting heart rate; raises on failure.

    Args:
        event: The ``health_sleep.changed`` event.
    """
    payload = platform_event_versioning.parse_payload(health_sleep_events.SleepChangedPayload, event)
    _recompute(payload.user_id, request=True)
    logger.debug(
        "Recomputed the daily training loads for a sleep change", extra=core_logger.context(user_id=payload.user_id)
    )


def recompute_sleep_priority_for_event(event: Event) -> None:
    """Recompute the daily loads of a user who reordered their sources of sleep; raises on failure.

    Another order may pick another night, and its resting heart rate, for any past date. An order for another metric
    changes no night.

    Args:
        event: The ``health_data_sources.priority_changed`` event.
    """
    payload = platform_event_versioning.parse_payload(health_data_sources_events.PriorityChangedPayload, event)
    if payload.metric is not health_data_sources_constants.HealthMetric.SLEEP:
        return
    _recompute(payload.user_id, request=True)
    logger.debug(
        "Recomputed the daily training loads for another order of the sleep sources",
        extra=core_logger.context(user_id=payload.user_id),
    )


def recompute_body_profile_for_event(event: Event) -> None:
    """Recompute the daily loads of a user whose body profile changed; raises on failure.

    The gender sets the heart rate stress exponent, and the birthdate the estimated maximum heart rate.

    Args:
        event: The ``users.body_profile_changed`` event.
    """
    payload = platform_event_versioning.parse_payload(users_events.BodyProfileChangedPayload, event)
    _recompute(payload.user_id, request=True)
    logger.debug(
        "Recomputed the daily training loads for a body profile change",
        extra=core_logger.context(user_id=payload.user_id),
    )


def recompute_settings_for_event(event: Event) -> None:
    """Recompute the daily loads of a user whose training load settings changed; raises on failure.

    The settings write requested the recompute in its own transaction.

    Args:
        event: The ``training_load.settings_changed`` event.
    """
    payload = platform_event_versioning.parse_payload(training_load_events.SettingsChangedPayload, event)
    _recompute(payload.user_id, request=False)
    logger.debug(
        "Recomputed the daily training loads for a settings change", extra=core_logger.context(user_id=payload.user_id)
    )


def catch_up_bulk_import_for_event(event: Event) -> None:
    """Settle the efforts and recompute the loads a finished bulk import may have lost; raises on failure.

    Args:
        event: The ``activity.bulk_import_finished`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_ingestion_events.BulkImportFinishedPayload, event)
    if not payload.files_imported:
        logger.debug("Skipped the training load catch-up of a bulk import that added nothing")
        return
    training_load_scheduled_jobs.run_bulk_import_catch_up()
    logger.debug("Handled the end of a bulk import for training load")


def _schedule_catch_up_on_bus(event: Event) -> None:
    """Queue the catch-up on the scheduler, so the subscriber pool does not hold it for as long as it takes.

    Args:
        event: The ``activity.bulk_import_finished`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_ingestion_events.BulkImportFinishedPayload, event)
    if not payload.files_imported:
        logger.debug("Skipped the training load catch-up of a bulk import that added nothing")
        return
    training_load_scheduled_jobs.schedule_bulk_import_catch_up()


# Bus subscribers: swallow any error so a failed settle or recompute never breaks the write that published the event;
# the sweeps repair what they miss.
on_activity_created_settle_effort = best_effort(settle_created_effort_for_event)
on_activity_updated_settle_effort = best_effort(settle_updated_effort_for_event)
on_activity_deleted_recompute = best_effort(recompute_deleted_for_event)
on_entered_thresholds_changed_recompute = best_effort(recompute_entered_thresholds_for_event)
on_detected_thresholds_changed_recompute = best_effort(recompute_detected_thresholds_for_event)
on_sleep_changed_recompute = best_effort(recompute_sleep_for_event)
on_sleep_priority_changed_recompute = best_effort(recompute_sleep_priority_for_event)
on_body_profile_changed_recompute = best_effort(recompute_body_profile_for_event)
on_settings_changed_recompute = best_effort(recompute_settings_for_event)
on_bulk_import_finished_catch_up = best_effort(_schedule_catch_up_on_bus)


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register the training effort and daily load subscribers on the event bus.

    Args:
        events: The event-bus provider to subscribe on.
    """
    events.subscribe(activity_events.ACTIVITY_CREATED, on_activity_created_settle_effort)
    events.subscribe(activity_events.ACTIVITY_UPDATED, on_activity_updated_settle_effort)
    events.subscribe(activity_events.ACTIVITY_DELETED, on_activity_deleted_recompute)
    events.subscribe(
        training_thresholds_events.TRAINING_THRESHOLDS_ENTERED_CHANGED, on_entered_thresholds_changed_recompute
    )
    events.subscribe(
        training_thresholds_events.TRAINING_THRESHOLDS_DETECTED_CHANGED, on_detected_thresholds_changed_recompute
    )
    events.subscribe(health_sleep_events.HEALTH_SLEEP_CHANGED, on_sleep_changed_recompute)
    events.subscribe(
        health_data_sources_events.HEALTH_DATA_SOURCE_PRIORITY_CHANGED, on_sleep_priority_changed_recompute
    )
    events.subscribe(users_events.USERS_BODY_PROFILE_CHANGED, on_body_profile_changed_recompute)
    events.subscribe(training_load_events.TRAINING_LOAD_SETTINGS_CHANGED, on_settings_changed_recompute)
    events.subscribe(activity_ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED, on_bulk_import_finished_catch_up)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the training effort and daily load handlers as durable job subscribers.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    registry.register(activity_events.ACTIVITY_CREATED, CREATED_SUBSCRIBER_ID, settle_created_effort_for_event)
    registry.register(activity_events.ACTIVITY_UPDATED, UPDATED_SUBSCRIBER_ID, settle_updated_effort_for_event)
    registry.register(activity_events.ACTIVITY_DELETED, DELETED_SUBSCRIBER_ID, recompute_deleted_for_event)
    registry.register(
        training_thresholds_events.TRAINING_THRESHOLDS_ENTERED_CHANGED,
        ENTERED_THRESHOLDS_SUBSCRIBER_ID,
        recompute_entered_thresholds_for_event,
    )
    registry.register(
        training_thresholds_events.TRAINING_THRESHOLDS_DETECTED_CHANGED,
        DETECTED_THRESHOLDS_SUBSCRIBER_ID,
        recompute_detected_thresholds_for_event,
    )
    registry.register(health_sleep_events.HEALTH_SLEEP_CHANGED, SLEEP_SUBSCRIBER_ID, recompute_sleep_for_event)
    registry.register(
        health_data_sources_events.HEALTH_DATA_SOURCE_PRIORITY_CHANGED,
        SLEEP_PRIORITY_SUBSCRIBER_ID,
        recompute_sleep_priority_for_event,
    )
    registry.register(
        users_events.USERS_BODY_PROFILE_CHANGED, BODY_PROFILE_SUBSCRIBER_ID, recompute_body_profile_for_event
    )
    registry.register(
        training_load_events.TRAINING_LOAD_SETTINGS_CHANGED, SETTINGS_SUBSCRIBER_ID, recompute_settings_for_event
    )
    registry.register(
        activity_ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED,
        CATCH_UP_SUBSCRIBER_ID,
        catch_up_bulk_import_for_event,
        queue=core_job_queues.ENRICHMENT,
    )
