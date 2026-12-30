"""Constants of the weekly streak."""

from typing import Final

#: The highest weekly target: an activity every day.
DAYS_PER_WEEK: Final[int] = 7

#: The weeks in the history of a streak, the current one included.
RECENT_WEEKS: Final[int] = 12

#: The profile archive's section and entry name of the settings.
PROFILE_ARCHIVE_KEY: Final[str] = "streak_settings"
