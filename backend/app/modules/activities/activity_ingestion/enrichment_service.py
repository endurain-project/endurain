"""Re-attach owner-scoped domain context to a freshly-parsed activity.

The file parsers (:mod:`modules.activities.activity_file_import`) are **pure** —
they derive only what the file bytes contain and never touch the DB, privacy
settings or gear. This adapter seam re-attaches the domain context the file
cannot carry:

* the owner's **privacy defaults** (visibility + ``hide_*`` flags),
* the **gear ids** — whatever the source already resolved, with the user's
  default gear for the activity type filling in the gear types it gave none of,
* the **provider ids** on a provider sync.

It resolves no *provider* gear itself: the provider knows it is a provider, so
it resolves its own gear and hands ingestion the ids. This seam only adds the
defaults and drops the gear the activity type does not take.
"""

import uuid
from collections.abc import Sequence

from sqlalchemy.orm import Session

import core.logger as core_logger
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.users.users_default_gear.integration_service as users_default_gear_integration
import modules.users.users_privacy_settings.integration_service as users_privacy_settings_integration
import modules.users.users_privacy_settings.schema as users_privacy_settings_schema

logger = core_logger.get_logger(__name__)


def apply_privacy_defaults(
    activity: activity_contracts.ActivityCore,
    user_privacy_settings: users_privacy_settings_schema.UserPrivacySettingsRead,
) -> None:
    """Give an activity its owner's privacy defaults, the ``visibility`` and every ``hide_*`` field, in place.

    Args:
        activity: The activity to set them on (mutated in place).
        user_privacy_settings: The activity owner's privacy-settings DTO.
    """
    ups = user_privacy_settings
    activity.visibility = users_privacy_settings_integration.resolve_visibility(ups.default_activity_visibility)
    activity.hide_start_time = ups.hide_activity_start_time or False
    activity.hide_location = ups.hide_activity_location or False
    activity.hide_map = ups.hide_activity_map or False
    activity.hide_hr = ups.hide_activity_hr or False
    activity.hide_calories = ups.hide_activity_calories or False
    activity.hide_power = ups.hide_activity_power or False
    activity.hide_cadence = ups.hide_activity_cadence or False
    activity.hide_elevation = ups.hide_activity_elevation or False
    activity.hide_speed = ups.hide_activity_speed or False
    activity.hide_pace = ups.hide_activity_pace or False
    activity.hide_laps = ups.hide_activity_laps or False
    activity.hide_workout_sets_steps = ups.hide_activity_workout_sets_steps or False
    activity.hide_gear = ups.hide_activity_gear or False
    activity.hide_photos = ups.hide_activity_photos or False


def resolve_gear_ids(
    activity_type: activity_constants.ActivityType,
    user_id: uuid.UUID,
    db: Session,
    *,
    provider_gear_ids: Sequence[uuid.UUID] = (),
) -> list[uuid.UUID]:
    """Resolve the gear to associate with a parsed activity.

    The gear the source resolved (a provider sync matching its own synced gear, or a bulk import's manifest) comes
    first, then the user's default gear for the activity type fills in each gear type the source gave none of. Gear
    the activity type does not take is dropped, and only the first gear of each type is kept.

    Args:
        activity_type: The parsed activity's type.
        user_id: Owner user id.
        db: Database session.
        provider_gear_ids: Gear ids the source resolved, when it had any.

    Returns:
        The resolved gear ids; empty when no gear applies.
    """
    default_gear_ids = users_default_gear_integration.get_default_gear_for_activity_type(
        user_id, activity_type.stored, db
    )
    gear_ids = activity_integration.resolve_fitting_gear_ids(
        user_id, activity_type, [*provider_gear_ids, *default_gear_ids], db
    )
    logger.debug(
        "Resolved gear for a parsed activity",
        extra=core_logger.context(
            user_id=user_id,
            activity_type=activity_type.stored,
            gear_ids=gear_ids,
            from_provider=bool(provider_gear_ids),
        ),
    )
    return gear_ids


def enrich_parsed_activity(
    activity: activity_contracts.ActivityCore,
    *,
    user_id: uuid.UUID,
    user_privacy_settings: users_privacy_settings_schema.UserPrivacySettingsRead,
    db: Session,
    from_garmin: bool = False,
    provider_gear_ids: Sequence[uuid.UUID] = (),
    garminconnect_gear_ids: Sequence[str] = (),
    garmin_connect_activity_id: int | None = None,
) -> None:
    """Populate owner privacy defaults, gear, and Garmin ids on a parsed activity in place.

    The parser produced a domain-free ``Activity`` (no privacy flags, gear, or
    provider ids); this fills those from the owner's context before persistence. A multisport
    activity gets no gear, default or provider's: its legs carry the gear.

    Args:
        activity: The parsed activity to enrich (mutated in place).
        user_id: Owner user id.
        user_privacy_settings: The owner's privacy-settings DTO.
        db: Database session.
        from_garmin: Whether the activity originates from a Garmin Connect sync.
        provider_gear_ids: Gear ids the source resolved, when it had any.
        garminconnect_gear_ids: The Garmin Connect gear UUIDs recorded on the
            activity, for a Garmin sync.
        garmin_connect_activity_id: The Garmin Connect activity id, for a Garmin
            sync.
    """
    apply_privacy_defaults(activity, user_privacy_settings)

    # A multisport activity has no gear of its own; its legs carry it.
    has_gear = activity.activity_type is not activity_constants.ActivityType.MULTISPORT
    activity.gear_ids = (
        resolve_gear_ids(
            activity.activity_type,
            user_id,
            db,
            provider_gear_ids=provider_gear_ids,
        )
        if has_gear
        else []
    )

    if from_garmin:
        activity.garminconnect_activity_id = garmin_connect_activity_id
        activity.garminconnect_gear_ids = list(garminconnect_gear_ids) if has_gear else []
        logger.debug(
            "Attached Garmin provider ids to a parsed activity",
            extra=core_logger.context(
                user_id=user_id,
                garminconnect_activity_id=garmin_connect_activity_id,
            ),
        )

    logger.debug(
        "Enriched a parsed activity with owner context",
        extra=core_logger.context(
            user_id=user_id,
            visibility=activity.visibility,
            gear_ids=activity.gear_ids,
        ),
    )
