"""Contracts of the training load module."""

from dataclasses import dataclass
from datetime import date, datetime

from modules.activities.activity.constants import ActivityType
from modules.training.training_load.constants import TrainingLoadMethod
from modules.training.training_thresholds.constants import ThresholdMetric, ThresholdSource


@dataclass(frozen=True)
class ActivityLoad:
    """The training load of one activity.

    Attributes:
        load: Load, 100 for one hour at threshold; None without active time when no method applies.
        intensity: Intensity factor of the method; None for heart rate, an estimated load or no load.
        method: Method that gave the load.
        threshold_metric: Threshold the load was measured against; None for an estimated load.
        threshold_value: Value of that threshold, in its unit.
        threshold_source: Where that threshold came from.
        missing: Thresholds that would let a method with data measure the load, in method order; empty when one did.
        detail_locked: Whether the activity is older than the days the account sees in detail, so nothing else is set.
    """

    load: float | None
    intensity: float | None
    method: TrainingLoadMethod | None
    threshold_metric: ThresholdMetric | None
    threshold_value: float | None
    threshold_source: ThresholdSource | None
    missing: tuple[ThresholdMetric, ...]
    detail_locked: bool = False


@dataclass(frozen=True)
class LoadComputation:
    """Whether a user's stored daily loads are current.

    Attributes:
        requested_version: Counts the changes of what the loads read; each change adds one.
        computed_version: The ``requested_version`` the stored days were computed at; ``None`` before the first
            recompute.
        computed_at: When the stored days were last computed; ``None`` before the first recompute.
    """

    requested_version: int
    computed_version: int | None
    computed_at: datetime | None

    @property
    def pending(self) -> bool:
        """Whether a change came after the stored days were computed, or they never were."""
        return self.computed_version is None or self.computed_version < self.requested_version


@dataclass(frozen=True)
class TypeLoad:
    """The training load of one activity type on one day.

    Attributes:
        activity_type: The type; a leg of a multisport activity counts under its own.
        load: Sum of the loads of the day's activities of the type, measured and estimated together.
    """

    activity_type: ActivityType
    load: float


@dataclass(frozen=True)
class DayValues:
    """The training load numbers of one day.

    Attributes:
        date: Local date.
        load: Sum of the loads of the activities of the day.
        fitness: Long-term load average at the end of the day.
        fatigue: Short-term load average at the end of the day.
        form: Fitness minus fatigue at the end of the previous day.
        by_type: The load of each activity type of the day, in the order of the stored types; empty without any.
    """

    date: date
    load: float
    fitness: float
    fatigue: float
    form: float
    by_type: tuple[TypeLoad, ...] = ()


@dataclass(frozen=True)
class WeekLoad:
    """The load of the 7 days before a day, against the weeks before them.

    Attributes:
        load: Sum of the loads of the 7 days; None only with ``detail_locked``.
        change_percent: Change from the average week of the up to 28 days before them; None without 7 such days since
            the first load, or without any load in them.
        previous_loads: Load of each of the up to 4 whole weeks before them since the first load, oldest first; None
            only with ``detail_locked``.
        detail_locked: Whether a day it reads is older than the days the account sees in detail, so nothing else is set.
    """

    load: float | None
    change_percent: float | None
    previous_loads: tuple[float, ...] | None
    detail_locked: bool = False


@dataclass(frozen=True)
class LoadTrend:
    """The long-term daily average since the first load; both None with too little history or too few days with a load.

    Attributes:
        change_percent: Change of the average over the 28 days up to the previous day.
        average_load: The average at the end of the day.
        detail_locked: Whether both are withheld because the day the change is from is older than the days the account
            sees in detail; False when they are None for another reason.
    """

    change_percent: float | None
    average_load: float | None
    detail_locked: bool = False


@dataclass(frozen=True)
class LoadSeries:
    """The training load numbers of a window, and whether they are about to change.

    Attributes:
        start_date: First day of the window.
        end_date: Last day of the window.
        days: One entry per day of the window the account sees in detail, oldest first.
        updating: Whether the stored daily loads are being recomputed after a change, so the days, the week and the
            trend are those from before it.
        locked_through: Last day of the window older than the days the account sees in detail; None when the whole
            window is served.
        detail_days: How many days back the account sees detail; None when the whole window is served.
        week: The 7 days before the last day of the window.
        trend: The long-term average on the last day of the window.
    """

    start_date: date
    end_date: date
    days: list[DayValues]
    updating: bool
    locked_through: date | None
    detail_days: int | None
    week: WeekLoad
    trend: LoadTrend
