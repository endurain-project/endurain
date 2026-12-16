"""Typed seams of the sleep records for other modules. Never serialized."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, kw_only=True)
class RestingHeartRateStats:
    """The resting heart rate of a user's nights in a date range.

    Attributes:
        median: The median resting heart rate, in bpm; can have a fraction.
        nights: How many nights had a resting heart rate.
        latest_date: The date of the latest of those nights.
    """

    median: float
    nights: int
    latest_date: date
