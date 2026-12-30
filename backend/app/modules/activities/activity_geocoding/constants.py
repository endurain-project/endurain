"""Domain constants for activity geocoding."""

from typing import Final

#: Seconds one pass of the location backfill looks places up for, the lookup it is on finished.
BACKFILL_TIME_BUDGET_SECONDS: Final[float] = 600.0
