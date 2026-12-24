"""ORM↔schema transformation for user default gear.

``crud`` calls these at its edges so ORM rows never leave the persistence layer.
"""

import uuid

import modules.activities.activity.constants as activity_constants
import modules.users.users_default_gear.models as users_default_gear_models
import modules.users.users_default_gear.schema as users_default_gear_schema


def to_read_schema(
    default_gear: users_default_gear_models.UsersDefaultGear,
) -> users_default_gear_schema.UserDefaultGearRead:
    """Transform a user default gear ORM row into its read schema.

    Args:
        default_gear: The user default gear ORM instance, with its assignments.

    Returns:
        The user default gear as a schema, one assignment per activity type that has gear.
    """
    gear_ids_by_type: dict[int, list[uuid.UUID]] = {}
    for assignment in default_gear.assignments:
        gear_ids_by_type.setdefault(assignment.activity_type, []).append(assignment.gear_id)
    return users_default_gear_schema.UserDefaultGearRead(
        id=default_gear.id,
        user_id=default_gear.user_id,
        version=default_gear.version,
        assignments=[
            users_default_gear_schema.DefaultGearAssignment(
                activity_type=activity_constants.ActivityType.from_stored(activity_type), gear_ids=gear_ids
            )
            for activity_type, gear_ids in gear_ids_by_type.items()
        ],
    )
