"""Typed seams of the training thresholds module, for other modules. Never serialized."""

import statistics
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date, timedelta

import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.estimates as training_thresholds_estimates
import modules.training.training_thresholds.schema as training_thresholds_schema


@dataclass(frozen=True, kw_only=True)
class ResolvedThreshold:
    """A threshold value in force on a date, and where it came from.

    Attributes:
        value: The value, in the metric's unit (see ``ThresholdMetric``).
        source: Whether it was entered, measured or estimated.
        as_of: For an entered value, the date it took effect; for a measured one, the latest night it was
            measured from; for an estimate, the date it was estimated for.
    """

    value: float
    source: training_thresholds_constants.ThresholdSource
    as_of: date


@dataclass(frozen=True, kw_only=True)
class ThresholdTimeline:
    """Everything needed to resolve an athlete's thresholds on any date, held in memory.

    Resolving reads no database, so a series of dates and sports costs one load.

    Attributes:
        entered: Every threshold value the athlete recorded.
        birthdate: The athlete's date of birth, or ``None`` when unknown.
        resting_nights: The loaded nights that have a resting heart rate as ``(date, bpm)`` pairs, sorted by date.
            Only these are counted, so a date resolves as ``effective_threshold`` does only within the loaded range.
    """

    entered: tuple[training_thresholds_schema.TrainingThresholdRead, ...]
    birthdate: date | None
    resting_nights: tuple[tuple[date, float], ...]

    def resolve(
        self,
        metric: training_thresholds_constants.ThresholdMetric,
        sport: training_thresholds_constants.TrainingSport | None,
        on_date: date,
    ) -> ResolvedThreshold | None:
        """Return a threshold in force on a date, entered, measured or estimated, and where it came from.

        An entered value wins. Without one, the resting heart rate is the median of the nights in the window
        ending on the date, and the max heart rate is ``220 - age`` on the date; no other threshold has a
        fallback.

        Args:
            metric: The threshold.
            sport: The sport, or ``None`` for the value for all sports.
            on_date: The local date.

        Returns:
            The value and its source, or ``None`` when none is known.
        """
        entered = self._entered(metric, sport, on_date)
        if entered is not None:
            return entered
        if metric is training_thresholds_constants.ThresholdMetric.RESTING_HR:
            return self._measured_resting_hr(on_date)
        if metric is training_thresholds_constants.ThresholdMetric.MAX_HR and self.birthdate is not None:
            return ResolvedThreshold(
                value=float(training_thresholds_estimates.estimate_max_hr(self.birthdate, on_date)),
                source=training_thresholds_constants.ThresholdSource.ESTIMATED,
                as_of=on_date,
            )
        return None

    def _entered(
        self,
        metric: training_thresholds_constants.ThresholdMetric,
        sport: training_thresholds_constants.TrainingSport | None,
        on_date: date,
    ) -> ResolvedThreshold | None:
        """Return the recorded value of a threshold in force on a date.

        The first of these that has a value wins:

        1. the latest value for the sport that took effect on or before the date;
        2. the latest value for all sports that took effect on or before the date;
        3. the earliest value for the sport;
        4. the earliest value for all sports.

        A value for a sport therefore never changes the value in force on dates before it. A date earlier than
        every value takes the earliest one, so a value recorded today still covers older activities. For ``None``
        only the values for all sports count.

        Args:
            metric: The threshold.
            sport: The sport, or ``None`` for the value for all sports.
            on_date: The local date.

        Returns:
            The value in force, or ``None`` when the athlete recorded none in scope.
        """
        candidates = [
            row
            for row in self.entered
            if row.metric == metric and (row.sport is None or (sport is not None and row.sport == sport))
        ]
        if not candidates:
            return None

        def rank(row: training_thresholds_schema.TrainingThresholdRead) -> tuple[bool, bool, int, int]:
            in_force = row.effective_from <= on_date
            day = row.effective_from.toordinal()
            return (not in_force, row.sport is None, -day if in_force else 0, day)

        winner = min(candidates, key=rank)
        return ResolvedThreshold(
            value=float(winner.value),
            source=training_thresholds_constants.ThresholdSource.ENTERED,
            as_of=winner.effective_from,
        )

    def _measured_resting_hr(self, on_date: date) -> ResolvedThreshold | None:
        """Return the median resting heart rate of the nights up to a date, when there are enough of them.

        Args:
            on_date: The last night counted.

        Returns:
            The measured value, or ``None`` when fewer nights than the minimum have one.
        """
        window_start = on_date - timedelta(days=training_thresholds_constants.MEASURED_RESTING_HR_WINDOW_DAYS - 1)
        low = bisect_left(self.resting_nights, window_start, key=lambda night: night[0])
        high = bisect_right(self.resting_nights, on_date, key=lambda night: night[0])
        nights = self.resting_nights[low:high]
        if len(nights) < training_thresholds_constants.MEASURED_RESTING_HR_MIN_NIGHTS:
            return None
        return ResolvedThreshold(
            value=statistics.median(rate for _, rate in nights),
            source=training_thresholds_constants.ThresholdSource.MEASURED,
            as_of=nights[-1][0],
        )
