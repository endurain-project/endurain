"""Constants of the weekly streak."""

from enum import StrEnum
from typing import Final


class StreakTargetUnit(StrEnum):
    """What a weekly target counts.

    Attributes:
        DAYS: Days with at least one activity.
        ACTIVITIES: Activities, also several on a day.
    """

    DAYS = "days"
    ACTIVITIES = "activities"


#: The days of a week.
DAYS_PER_WEEK: Final[int] = 7

#: The highest weekly target of each unit: an activity every day, and three activities a day.
MAX_PER_WEEK: Final[dict[StreakTargetUnit, int]] = {
    StreakTargetUnit.DAYS: DAYS_PER_WEEK,
    StreakTargetUnit.ACTIVITIES: 3 * DAYS_PER_WEEK,
}

#: The weeks in the history of a streak, the current one included.
RECENT_WEEKS: Final[int] = 12

#: The profile archive's section and entry name of the settings.
PROFILE_ARCHIVE_KEY: Final[str] = "streak_settings"
