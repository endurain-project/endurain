"""Application logic for user default gear.

Decides who may edit which settings and which gears they may point at, and owns the
commit for the user's own requests. What other modules may consume lives in
:mod:`modules.users.users_default_gear.integration_service`.
"""

import uuid
from collections.abc import Iterable
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

import core.etag as core_etag
import core.exceptions as core_exceptions
import core.logger as core_logger
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activities_integration
import modules.gears.gear.constants as gears_constants
import modules.gears.gear.integration_service as gears_integration
import modules.users.users_default_gear.crud as users_default_gear_crud
import modules.users.users_default_gear.schema as users_default_gear_schema

logger = core_logger.get_logger(__name__)

#: The fields an archived default gear record may hold.
_ARCHIVED_FIELDS = frozenset({"id", "user_id", "version", "assignments"})


def get_default_gear(user_id: uuid.UUID, db: Session) -> users_default_gear_schema.UserDefaultGearRead | None:
    """Return a user's default gear settings.

    Args:
        user_id: The user to read settings for.
        db: Database session.

    Returns:
        The default gear settings, or None if the user has none.
    """
    return users_default_gear_crud.get_user_default_gear_by_user_id(user_id, db)


def stage_default_gear_edit(
    user_default_gear: users_default_gear_schema.UserDefaultGearUpdate,
    user_id: uuid.UUID,
    db: Session,
    *,
    if_match: str,
) -> users_default_gear_schema.UserDefaultGearRead:
    """Stage an update of a user's default gear after checking the gear fits each activity type.

    Args:
        user_default_gear: The new default gear of each listed activity type.
        user_id: The user whose settings are edited.
        db: Database session.
        if_match: The ``If-Match`` precondition, or ``*`` to overwrite.

    Returns:
        The updated default gear settings.

    Raises:
        NotFoundError: If a gear is not the user's, or the user has no settings.
        InvalidInputError: If a gear does not fit its activity type, or two gears of one type are listed for it.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    for assignment in user_default_gear.assignments:
        activities_integration.require_gear_fits(user_id, assignment.activity_type, assignment.gear_ids, db)

    return users_default_gear_crud.edit_user_default_gear(user_default_gear, user_id, db, if_match=if_match)


def stage_default_gear_fill(
    proposed: Iterable[tuple[activity_constants.ActivityType, uuid.UUID]], user_id: uuid.UUID, db: Session
) -> int:
    """Stage the proposed default gear that fills an empty slot; the caller commits.

    A proposal is added only when the user owns the gear, the activity type takes its gear type, and the activity type
    has no default gear of that gear type yet. Any other proposal is left out, so an existing default is never
    replaced. The user's settings are created when missing, and their version moves only when something is added.

    Args:
        proposed: The ``(activity type, gear id)`` pairs to add, the first of two for one slot winning.
        user_id: The user whose settings are filled.
        db: Database session.

    Returns:
        How many assignments were added.
    """
    pairs = list(proposed)
    if not pairs:
        return 0
    # The gear is locked before the settings, the order a gear deletion and an edit of the default gear take them in.
    gears_integration.get_gear_types(user_id, [gear_id for _, gear_id in pairs], db)
    current = users_default_gear_crud.get_user_default_gear_for_update(
        user_id, db
    ) or users_default_gear_crud.create_user_default_gear(user_id, db)
    held = {assignment.activity_type: list(assignment.gear_ids) for assignment in current.assignments}
    additions: list[tuple[int, uuid.UUID]] = []
    for activity_type, gear_id in pairs:
        gear_ids = held.get(activity_type, [])
        if gear_id in gear_ids:
            continue
        try:
            activities_integration.require_gear_fits(user_id, activity_type, [*gear_ids, gear_id], db)
        except core_exceptions.NotFoundError, core_exceptions.InvalidInputError:
            continue
        held[activity_type] = [*gear_ids, gear_id]
        additions.append((activity_type.stored, gear_id))
    users_default_gear_crud.add_assignments(user_id, additions, db)
    logger.debug(
        "Default gear filled",
        extra=core_logger.context(user_id=user_id, proposed=len(pairs), added=len(additions)),
    )
    return len(additions)


def _restored_gear_ids(archived: object, gears_id_mapping: dict[uuid.UUID, uuid.UUID]) -> list[uuid.UUID]:
    """Return the stored gear archived gear ids were restored as, leaving out those that were not restored.

    Args:
        archived: The archived gear ids.
        gears_id_mapping: The archived-to-stored gear ids.

    Returns:
        The restored gear ids.
    """
    restored = []
    for value in archived if isinstance(archived, list) else []:
        try:
            gear_id = gears_id_mapping.get(uuid.UUID(value)) if isinstance(value, str) else None
        except ValueError:
            gear_id = None
        if gear_id is not None:
            restored.append(gear_id)
    return restored


def _archived_assignments(record: dict[str, Any]) -> list[tuple[object, object]]:
    """Return the ``(activity type, gear ids)`` pairs of an archived default gear record.

    Args:
        record: The archived default gear settings.

    Returns:
        The archived activity type and gear of each assignment, as the archive holds them.
    """
    assignments = record.get("assignments")
    return [
        (assignment.get("activity_type"), assignment.get("gear_ids"))
        for assignment in (assignments if isinstance(assignments, list) else [])
        if isinstance(assignment, dict)
    ]


def restore_profile_default_gear(
    record: dict[str, Any], ids: dict[str, dict[uuid.UUID, uuid.UUID]], user_id: uuid.UUID, db: Session
) -> bool:
    """Stage the default gear of a profile archive, moved onto the restored gears; the caller commits.

    The archive's default gear replaces the user's: an activity type the archive gives no fitting gear has none.

    Args:
        record: The archived default gear settings.
        ids: The ids restored so far; the archived-to-stored gear ids are read from ``"gears"``.
        user_id: The importing user.
        db: Database session.

    Returns:
        True when the settings were staged; False when the archive's were invalid.
    """
    current = users_default_gear_crud.get_user_default_gear_by_user_id(user_id, db)
    if current is None:
        logger.debug("No existing user default gear, creating new record")
        current = users_default_gear_crud.create_user_default_gear(user_id, db)

    # The archive's record and owner are the exporting account's; the update names neither.
    if not set(record) <= _ARCHIVED_FIELDS:
        logger.warning("Skipped invalid user default gear")
        return False
    gears_id_mapping = ids.get(gears_constants.PROFILE_ARCHIVE_KEY, {})
    try:
        update = users_default_gear_schema.UserDefaultGearUpdate.model_validate(
            {
                "assignments": [
                    {"activity_type": activity_type, "gear_ids": _restored_gear_ids(gear_ids, gears_id_mapping)}
                    for activity_type, gear_ids in _archived_assignments(record)
                ]
            }
        )
    except ValidationError:
        logger.warning("Skipped invalid user default gear")
        return False
    fitting = []
    for assignment in update.assignments:
        gear_ids = activities_integration.resolve_fitting_gear_ids(
            user_id, assignment.activity_type, assignment.gear_ids, db
        )
        if len(gear_ids) < len(assignment.gear_ids):
            logger.warning(
                "Skipped archived default gear that does not fit its activity type",
                extra=core_logger.context(activity_type=assignment.activity_type),
            )
        if gear_ids:
            fitting.append(assignment.model_copy(update={"gear_ids": gear_ids}))
    restored_types = {assignment.activity_type for assignment in fitting}
    cleared = [
        users_default_gear_schema.DefaultGearAssignment(activity_type=assignment.activity_type, gear_ids=[])
        for assignment in current.assignments
        if assignment.activity_type not in restored_types
    ]
    users_default_gear_crud.edit_user_default_gear(
        users_default_gear_schema.UserDefaultGearUpdate(assignments=[*fitting, *cleared]), user_id, db, if_match="*"
    )
    logger.debug("Imported user default gear")
    return True


def edit_default_gear(
    user_default_gear: users_default_gear_schema.UserDefaultGearUpdate,
    user_id: uuid.UUID,
    db: Session,
    *,
    if_match: str,
) -> users_default_gear_schema.UserDefaultGearRead:
    """Update a user's default gear settings and commit.

    Args:
        user_default_gear: The fields to change.
        user_id: The user whose settings are edited.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated default gear settings.

    Raises:
        NotFoundError: If a gear is not the user's, or the user has no settings.
        InvalidInputError: If a gear does not fit its activity type, or two gears of one type are listed for it.
        PreconditionFailedError: If the settings changed since the client read them.
    """
    with core_etag.refuse_stale_write(
        db,
        "default gear",
        lambda: users_default_gear_crud.get_user_default_gear_by_user_id(user_id, db) is not None,
        "User default gear not found",
    ):
        updated = stage_default_gear_edit(user_default_gear, user_id, db, if_match=if_match)
        db.commit()
    logger.debug("Default gear updated", extra=core_logger.context(user_id=user_id))
    return updated
