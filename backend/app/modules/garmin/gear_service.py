"""Garmin Connect gear sync: store the user's gear and assign it to their activities."""

import uuid
from typing import Any

from sqlalchemy.orm import Session

import core.database as core_database
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.garmin.client_service as garmin_client_service
import modules.garmin.connect_client_service as garmin_connect_client_service
import modules.garmin.crud as garmin_crud
import modules.garmin.rate_limit_store as garmin_rate_limit_store
import modules.garmin.service as garmin_service
import modules.gears.gear.integration_service as gears_integration
import modules.gears.gear.schema as gears_schema

logger = core_logger.get_logger(__name__)


def gear_list(answer: object) -> list[dict[str, Any]]:
    """Return the gear Garmin Connect answered with.

    garminconnect types its gear answers as a JSON object, but Garmin answers with a list of gear pieces.

    Args:
        answer: What garminconnect returned for a gear request.

    Returns:
        The gear pieces.

    Raises:
        DependencyFailedError: When Garmin Connect answered with something other than a list.
    """
    if not isinstance(answer, list):
        raise core_exceptions.DependencyFailedError("Garmin Connect answered a gear request in an unexpected shape")
    return answer


def fetch_and_process_gear(
    garminconnect_client: garmin_connect_client_service.ConnectClient, user_id: uuid.UUID
) -> int:
    """Fetch the user's Garmin Connect gear and store the pieces not stored yet.

    Garmin is called with no session open; the gear is stored in one short one.

    Args:
        garminconnect_client: A client authenticated as the user.
        user_id: The gear's owner.

    Returns:
        The number of gear pieces that were not stored yet.
    """
    last_used_device = garminconnect_client.get_device_last_used()
    gears = gear_list(garminconnect_client.get_gear(last_used_device["userProfileNumber"]))

    with core_database.SessionLocal() as db:
        new_gears = [new_gear for gear in gears if (new_gear := process_gear(gear, user_id, db)) is not None]
        gears_integration.create_multiple_gears(new_gears, user_id, db)
        db.commit()

    logger.info(
        "Garmin Connect gear processed",
        extra=core_logger.context(user_id=user_id, count=len(new_gears)),
    )
    return len(new_gears)


def process_gear(gear: dict[str, Any], user_id: uuid.UUID, db: Session) -> gears_schema.GearCreate | None:
    """Build the local gear for a Garmin Connect gear piece.

    Args:
        gear: The Garmin Connect gear payload.
        user_id: The gear's owner.
        db: Database session.

    Returns:
        The gear to create, or ``None`` when it is already stored.
    """
    # Get the gear by garminconnect uuid from user id
    gear_db = gears_integration.get_gear_by_garminconnect_id(gear["uuid"], user_id, db)

    # Skip existing gear
    if gear_db:
        return None

    new_gear = gears_schema.GearCreate(
        brand=gear["gearMakeName"] if gear["gearMakeName"] else None,
        model=gear["gearModelName"] if gear["gearModelName"] else None,
        nickname=(gear["displayName"] if gear["displayName"] else gear["customMakeModel"]),
        gear_type=(gears_schema.GearType.BIKE if gear["gearTypeName"] == "Bike" else gears_schema.GearType.SHOES),
        user_id=user_id,
        active=gear["gearStatusName"] == "active",
        garminconnect_gear_id=gear["uuid"],
    )

    return new_gear


def match_gear_for_activity(
    activity: activity_contracts.ActivityGarminGearRef,
    gears: list[gears_schema.GearRead],
) -> list[uuid.UUID]:
    """Return the local gear IDs matching this activity's Garmin gear, in Garmin's order; empty when none match."""
    by_garmin_id = {gear.garminconnect_gear_id: gear.id for gear in gears if gear.garminconnect_gear_id is not None}
    return [by_garmin_id[garmin_id] for garmin_id in activity.garminconnect_gear_ids if garmin_id in by_garmin_id]


def resolve_synced_gear_ids(
    user_id: uuid.UUID, garminconnect_gear: list[dict[str, Any]] | None, db: Session
) -> tuple[uuid.UUID, ...]:
    """Resolve a downloaded activity's Garmin gear to local gear IDs.

    Resolved here, before the file reaches ingestion, so the ingestion seam never
    has to ask a provider module whether gear sync is on or which local gear a
    Garmin UUID maps to. Ingestion keeps the first gear of each type the activity type takes.

    Args:
        user_id: Owner user ID.
        garminconnect_gear: Garmin gear metadata (``[{"uuid": ...}, ...]``) from
            the activity download, when the activity has any.
        db: Database session.

    Returns:
        The local gear IDs, in Garmin's order; empty when gear sync is off, the account's token is invalid, the
        activity has no gear, or no local gear matches.
    """
    if not garminconnect_gear:
        return ()
    link = garmin_service.get_linked_garmin_link(user_id, db)
    if link is None or not link.sync_gear:
        return ()
    gears = (
        gears_integration.get_gear_by_garminconnect_id(garmin_gear["uuid"], user_id, db)
        for garmin_gear in garminconnect_gear
    )
    return tuple(gear.id for gear in gears if gear is not None)


def set_activities_gear(user_id: uuid.UUID, db: Session) -> int:
    """Assign local gear to the user's activities that carry a Garmin Connect gear id.

    Args:
        user_id: The activities' owner.
        db: Database session.

    Returns:
        The number of activities whose gear was set.
    """
    gears = gears_integration.get_gear_user(user_id, db)

    assigned = 0
    for page in core_pagination.iter_keyset_pages(
        lambda after_id: activity_integration.list_garminconnect_gear_activity_refs(user_id, db, after_id=after_id),
        lambda activity: activity.id,
    ):
        # {activity_id: [gear_id, ...]} for the page's activities that have a match
        gear_assignments = {
            activity.id: matched_gear_ids
            for activity in page
            if (matched_gear_ids := match_gear_for_activity(activity, gears))
        }
        if gear_assignments:
            assigned += activity_integration.assign_activities_gear(user_id, gear_assignments, db)
        # Ends the read transaction, so a long history never holds one open
        db.commit()

    logger.debug(
        "Garmin Connect gear set on activities",
        extra=core_logger.context(user_id=user_id, count=assigned),
    )
    return assigned


def get_user_gear(user_id: uuid.UUID, rate_limits: garmin_rate_limit_store.GarminRateLimitStore) -> bool:
    """Fetch a user's Garmin Connect gear, store it and assign it to their activities.

    An expired token unlinks the account and notifies the user. Gear sync is switched on only
    once the gear was fetched.

    Args:
        user_id: The user to sync.
        rate_limits: The shared Garmin Connect rate-limit state.

    Returns:
        True when the gear was synced, False when the account is not linked, was unlinked, is linked with a personal
        API key (which reaches no gear), or Garmin Connect rejected its token.
    """
    logger.info(
        "Started Garmin Connect gear processing",
        extra=core_logger.context(user_id=user_id),
    )

    with garmin_service.linked_session(user_id, rate_limits) as session:
        if session is None:
            return False
        client = session.client
        if not isinstance(client, garmin_connect_client_service.ConnectClient):
            # A sync queued before the account was re-linked with a personal API key.
            logger.info(
                "Garmin Connect gear not synced: the account is linked with a personal API key",
                extra=core_logger.context(user_id=user_id),
            )
            return False
        try:
            fetch_and_process_gear(client, user_id)
        except garmin_client_service.GarminAuthRejectedError as err:
            garmin_service.handle_rejected_token(user_id, session, err)
            return False
        except garmin_client_service.GarminRateLimitedError as err:
            raise garmin_service.rate_limit_error(err, user_id, rate_limits) from err

    with core_database.SessionLocal() as db:
        # The account may have been unlinked while the gear was being fetched
        if not garmin_crud.set_garminconnect_sync_gear_if_linked(user_id, True, db):
            logger.info("Garmin Connect unlinked during the gear sync", extra=core_logger.context(user_id=user_id))
            return False
        db.commit()
        logger.info(
            "Will parse current activities and set gear if applicable",
            extra=core_logger.context(user_id=user_id),
        )
        num_gear_activities_set = set_activities_gear(user_id, db)

    logger.info(
        "Activities where gear was set",
        extra=core_logger.context(user_id=user_id, count=num_gear_activities_set),
    )
    return True
