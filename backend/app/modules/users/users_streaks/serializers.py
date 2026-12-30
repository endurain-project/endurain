"""ORM↔schema transformation for user streak settings.

``crud`` calls these at its edges so ORM rows never leave the persistence layer.
"""

import modules.activities.activity.constants as activity_constants
import modules.users.users_streaks.constants as streaks_constants
import modules.users.users_streaks.models as streaks_models
import modules.users.users_streaks.schema as streaks_schema


def to_read_schema(settings: streaks_models.UsersStreakSettings) -> streaks_schema.UserStreakSettingsRead:
    """Transform a streak settings ORM row into its read schema.

    Args:
        settings: The streak settings ORM instance.

    Returns:
        The streak settings as a schema.
    """
    return streaks_schema.UserStreakSettingsRead(
        id=settings.id,
        user_id=settings.user_id,
        enabled=settings.enabled,
        target_unit=streaks_constants.StreakTargetUnit(settings.target_unit),
        min_per_week=settings.min_per_week,
        activity_types=[activity_constants.ActivityType.from_stored(stored) for stored in settings.activity_types],
        version=settings.version,
    )
