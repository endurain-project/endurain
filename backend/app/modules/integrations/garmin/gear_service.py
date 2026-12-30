"""Garmin gear: store the user's Garmin Connect or data export gear and assign it to their activities."""

import os
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import jasil.audit as jasil_audit
from pydantic import ValidationError
from sqlalchemy.orm import Session

import core.database as core_database
import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import core.logger as core_logger
import core.pagination as core_pagination
import core.text_imports as core_text_imports
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.gears.gear.integration_service as gears_integration
import modules.gears.gear.schema as gears_schema
import modules.integrations.garmin.audit_actions as garmin_audit_actions
import modules.integrations.garmin.client_service as garmin_client_service
import modules.integrations.garmin.connect_client_service as garmin_connect_client_service
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.crud as garmin_crud
import modules.integrations.garmin.rate_limit_store as garmin_rate_limit_store
import modules.integrations.garmin.service as garmin_service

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

    return _new_gear(gear, gear.get("displayName") or gear["customMakeModel"], user_id)


def _new_gear(
    gear: Mapping[str, Any], nickname: str, user_id: uuid.UUID, *, acquired_on: date | None = None
) -> gears_schema.GearCreate:
    """Build the local gear of a Garmin gear piece.

    Args:
        gear: The gear piece, as Garmin Connect or a data export describes it; an export has no make and model apart.
        nickname: The name to store it under.
        user_id: The gear's owner.
        acquired_on: When the user got it; ``None`` for today.

    Returns:
        The gear to create.
    """
    return gears_schema.GearCreate(
        brand=gear.get("gearMakeName") or None,
        model=gear.get("gearModelName") or None,
        nickname=nickname,
        gear_type=(gears_schema.GearType.BIKE if gear["gearTypeName"] == "Bike" else gears_schema.GearType.SHOES),
        user_id=user_id,
        active=gear["gearStatusName"] == "active",
        garminconnect_gear_id=gear["uuid"],
        acquired_on=acquired_on,
    )


@dataclass(frozen=True, slots=True)
class _ExportGear:
    """The gear a Garmin data export lists.

    Attributes:
        pieces: The gear pieces, by the number the export's other lists name them with.
        activity_pieces: The number of each piece an activity was done with, by Garmin Connect activity id.
        default_pieces: The ``(Garmin activity type, number)`` pairs the user made a default.
    """

    pieces: dict[int, dict[str, Any]]
    activity_pieces: dict[str, list[int]]
    default_pieces: list[tuple[str, int]]


@dataclass(frozen=True, slots=True)
class ExportGearUse:
    """What a Garmin data export says the user's gear is used for.

    Attributes:
        by_activity: The ids of the gear each activity was done with, by Garmin Connect activity id.
        defaults: The ``(activity type, gear id)`` pairs of the default gear.
    """

    by_activity: Mapping[str, tuple[uuid.UUID, ...]] = field(default_factory=dict)
    defaults: tuple[tuple[activity_constants.ActivityType, uuid.UUID], ...] = ()


def _read_export_gear(
    read_member: activity_ingestion_integration.ArchiveMemberReader, member_names: Collection[str]
) -> _ExportGear:
    """Read the gear files of a Garmin data export.

    Args:
        read_member: Reads a member of the archive by name.
        member_names: The archive's member names, among which the gear files are found.

    Returns:
        The gear; empty when the export has no gear file.

    Raises:
        InvalidInputError: When a gear file is damaged or does not have the shape of one.
        PayloadTooLargeError: When it is over the size cap of a member read into memory, or the gear files hold more
            values than an import keeps in memory.
    """
    gear = _ExportGear({}, {}, [])
    budget = core_text_imports.JsonBudget(garmin_constants.BULK_IMPORT_MAX_JSON_VALUES)
    for name in sorted(filter(is_export_gear_file, member_names)):
        try:
            for part in budget.load(read_member(name, core_file_uploads.MAX_READ_MEMBER_BYTES) or b""):
                gear.pieces.update({int(piece["gearPk"]): dict(piece) for piece in part["gearDTOS"]})
                for uses in part.get("gearActivityDTOs", {}).values():
                    for use in uses:
                        gear.activity_pieces.setdefault(str(use["activityId"]), []).append(int(use["gearPk"]))
                gear.default_pieces.extend(
                    (str(default["activityType"]), int(default["gearPk"]))
                    for default in part.get("gearActivityTypeDTOS", [])
                    if default["defaultFlag"]
                )
        except (
            *core_file_uploads.UNREADABLE_MEMBER_ERRORS,
            AttributeError,
            KeyError,
            OverflowError,
            TypeError,
            ValueError,
        ) as err:
            raise core_exceptions.InvalidInputError("The export's gear file is not readable") from err
    return gear


def is_export_gear_file(member_name: str) -> bool:
    """Whether a member of a Garmin data export is its list of gear.

    Args:
        member_name: The member's path inside the export.

    Returns:
        True for a visible ``*_gear.json`` file.
    """
    base = os.path.basename(member_name)
    return (
        base.endswith(garmin_constants.BULK_IMPORT_GEAR_SUFFIX)
        and not base.startswith(".")
        and not member_name.startswith("__MACOSX/")
    )


def _export_gear_name(piece: Mapping[str, Any]) -> str:
    """Return the name a gear piece of an export is stored under.

    Args:
        piece: The gear piece.

    Returns:
        Its name, cut to what a nickname holds; empty when it has none that can be stored.
    """
    name = piece.get("displayName") or piece.get("customMakeModel")
    return core_text_imports.fit_display_name(name.strip(), str(piece["gearPk"])) if isinstance(name, str) else ""


def _export_gear_to_create(piece: Mapping[str, Any], user_id: uuid.UUID) -> gears_schema.GearCreate | None:
    """Build the local gear of a gear piece of an export.

    Args:
        piece: The gear piece.
        user_id: The gear's owner.

    Returns:
        The gear, or ``None`` when the piece has no name or lacks what a gear needs.
    """
    try:
        acquired_on = date.fromisoformat(piece.get("dateBegin", ""))
    except TypeError, ValueError:
        acquired_on = None
    nickname = _export_gear_name(piece)
    try:
        return _new_gear(piece, nickname, user_id, acquired_on=acquired_on) if nickname else None
    except KeyError, ValidationError:
        return None


def _stored_export_gear(gear: _ExportGear, user_id: uuid.UUID, db: Session) -> dict[int, gears_schema.GearRead]:
    """Find the user's gear each piece of an export is: the one with its Garmin id, or else the one of its name.

    Args:
        gear: The export's gear.
        user_id: The gear's owner.
        db: Database session.

    Returns:
        The stored gear by the piece's number; a piece that is not stored is left out.
    """
    stored = gears_integration.get_gear_user(user_id, db)
    by_garmin_id = {item.garminconnect_gear_id: item for item in stored if item.garminconnect_gear_id is not None}
    by_name = {item.nickname.casefold(): item for item in stored}
    found = {
        number: by_garmin_id.get(str(piece.get("uuid"))) or by_name.get(_export_gear_name(piece).casefold())
        for number, piece in gear.pieces.items()
    }
    return {number: item for number, item in found.items() if item is not None}


def import_export_gear(
    user_id: uuid.UUID,
    read_member: activity_ingestion_integration.ArchiveMemberReader,
    member_names: Collection[str],
    db: Session,
) -> activity_ingestion_integration.ImportedGear:
    """Stage the gear a Garmin data export lists; the caller commits.

    A piece the user already has, by its Garmin id or its name, is skipped.

    Args:
        user_id: The importing user.
        read_member: Reads a member of the archive by name.
        member_names: The archive's member names.
        db: Database session.

    Returns:
        The gear created and skipped; an export has no gear components.

    Raises:
        InvalidInputError: When the export's gear file cannot be read.
        PayloadTooLargeError: When it is over the size cap.
    """
    gear = _read_export_gear(read_member, member_names)
    known = _stored_export_gear(gear, user_id, db)
    # Two pieces with one Garmin id are the same gear, which is stored once.
    new_pieces = {
        str(piece.get("uuid") or number): piece for number, piece in gear.pieces.items() if number not in known
    }
    created = gears_integration.create_multiple_gears(
        [_export_gear_to_create(piece, user_id) for piece in new_pieces.values()], user_id, db
    )
    skipped = len(gear.pieces) - len(created)
    if created:
        jasil_audit.stage(
            db,
            garmin_audit_actions.GEAR_IMPORT,
            target_type="user",
            target_id=str(user_id),
            target_owner_id=str(user_id),
            details=garmin_audit_actions.GearImportDetails(count=len(created), skipped=skipped),
        )
    return activity_ingestion_integration.ImportedGear(gear_ids=created, gear_skipped=skipped)


def activity_type_of(garmin_type: str) -> activity_constants.ActivityType | None:
    """Return Endurain's activity type for one of Garmin Connect's.

    Args:
        garmin_type: The type's key in Garmin Connect, such as ``trail_running``.

    Returns:
        The type, or ``None`` when Endurain has none for it.
    """
    stored = activity_constants.ACTIVITY_NAME_TO_ID.get(garmin_type.lower())
    return None if stored is None else activity_constants.ActivityType.from_stored(stored)


def resolve_export_gear(
    user_id: uuid.UUID,
    read_member: activity_ingestion_integration.ArchiveMemberReader,
    member_names: Collection[str],
) -> ExportGearUse:
    """Resolve what a Garmin data export says its gear is used for to the user's gear.

    Args:
        user_id: The importing user.
        read_member: Reads a member of the archive by name.
        member_names: The archive's member names.

    Returns:
        The gear of each activity, and the default gear; a type two pieces of one kind are the default of has none.

    Raises:
        InvalidInputError: When the export's gear file cannot be read.
        PayloadTooLargeError: When it is over the size cap.
    """
    gear = _read_export_gear(read_member, member_names)
    if not gear.pieces:
        return ExportGearUse()
    with core_database.SessionLocal() as db:
        stored = _stored_export_gear(gear, user_id, db)
    claims: dict[tuple[activity_constants.ActivityType, gears_schema.GearType], set[uuid.UUID]] = {}
    for garmin_type, number in gear.default_pieces:
        activity_type = activity_type_of(garmin_type)
        if activity_type is not None and number in stored:
            claims.setdefault((activity_type, stored[number].gear_type), set()).add(stored[number].id)
    return ExportGearUse(
        by_activity={
            activity_id: tuple(stored[number].id for number in numbers if number in stored)
            for activity_id, numbers in gear.activity_pieces.items()
        },
        defaults=tuple(
            (activity_type, next(iter(ids))) for (activity_type, _kind), ids in claims.items() if len(ids) == 1
        ),
    )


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
            garmin_service.handle_rejected_token(user_id, session, err, rate_limits)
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
