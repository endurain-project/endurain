"""Entry point for an activity the athlete enters by hand, with no recording.

The route's body carries what the athlete knows: the sport, the start, the duration and optionally the distance,
the elevation, the calories and the notes. This builds the parsed activity from it, with the end time, the average
speed and the pace derived, the owner's privacy defaults and the gear, and hands it to the activities core, which
refuses an entry of an effort the owner already has. Replacing the entry by a recording of the same effort is the
ingestion core's work, as for any activity.
"""

import uuid
from datetime import timedelta

from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.logger as core_logger
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.enrichment_service as activity_ingestion_enrichment_service
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.activities.computation as activities_computation
import modules.users.users_privacy_settings.integration_service as users_privacy_settings_integration

logger = core_logger.get_logger(__name__)


def create_manual_activity(
    user_id: uuid.UUID,
    body: activity_ingestion_schema.ManualActivityCreate,
    db: Session,
    *,
    app: activity_contracts.SourceApp = activity_contracts.SourceApp(),
) -> activity_schema.ActivityRead:
    """Store an activity the athlete entered by hand and commit it.

    Args:
        user_id: The owner.
        body: What the athlete entered.
        db: Database session.
        app: The app it was entered with.

    Returns:
        The stored activity, with its likes and comment summary as the read route answers it.

    Raises:
        NotFoundError: When the owner's privacy settings, or a gear given, do not exist.
        InvalidInputError: When a gear given does not fit the sport or two are of one gear type.
        SameEffortExistsError: When the owner already has an activity of the same effort.
        ProcessingError: When the activity could not be created.
    """
    user_privacy_settings = users_privacy_settings_integration.get_privacy_settings(user_id, db)
    if user_privacy_settings is None:
        raise core_exceptions.NotFoundError("User privacy settings not found")

    duration_seconds = float(body.duration_seconds)
    average_speed, pace = activities_computation.average_speed_and_pace(body.distance, duration_seconds)
    activity = activity_contracts.ActivityCore(
        user_id=user_id,
        name=body.name,
        activity_type=body.activity_type,
        start_time=body.start_time,
        end_time=body.start_time + timedelta(seconds=body.duration_seconds),
        timezone=body.timezone,
        total_elapsed_time=duration_seconds,
        total_timer_time=duration_seconds,
        distance=body.distance,
        average_speed=average_speed,
        pace=pace,
        elevation_gain=body.elevation_gain,
        calories=body.calories,
        calories_method=activity_constants.CaloriesMethod.RECORDED if body.calories is not None else None,
        workout_rpe=body.workout_rpe,
        workout_feeling=body.workout_feeling,
        description=body.description,
        private_notes=body.private_notes,
    )
    activity_ingestion_enrichment_service.apply_privacy_defaults(activity, user_privacy_settings)
    if body.visibility is not None:
        activity.visibility = body.visibility
    if body.gear_ids is None:
        activity.gear_ids = activity_ingestion_enrichment_service.resolve_gear_ids(body.activity_type, user_id, db)
    else:
        activity_integration.require_gear_fits(user_id, body.activity_type, body.gear_ids, db)
        activity.gear_ids = body.gear_ids

    stored = activity_integration.store_manual_activity(
        activity_contracts.ParsedActivity(activity=activity), db, app=app
    )
    # Read in the transaction, under the matching lock: the answer is the activity as created, with its one manual
    # source, before a recording of the effort can reach it.
    created = activity_integration.get_activity_with_social(stored.id, user_id, db)
    db.commit()
    logger.info("Stored a manual activity", extra=core_logger.context(user_id=user_id, activity_id=stored.id))
    return created
