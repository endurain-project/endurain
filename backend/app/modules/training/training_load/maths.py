"""Pure training load formulas; every method gives 100 for one hour at threshold."""

import math
import statistics
from collections.abc import Collection, Mapping, Sequence
from datetime import date, timedelta

from modules.training.training_load import constants
from modules.training.training_load.contracts import DayValues, LoadTrend, WeekLoad

_SECONDS_PER_HOUR = 3600.0
_FITNESS_RATE = 1 - math.exp(-1 / constants.FITNESS_DAYS)
_FATIGUE_RATE = 1 - math.exp(-1 / constants.FATIGUE_DAYS)


def power_load(active_seconds: float, normalized_power: float, ftp: float) -> tuple[float, float] | None:
    """Compute the load from normalized power: ``hours * IF^2 * 100``.

    Args:
        active_seconds: Timer time of the activity, in seconds.
        normalized_power: Normalized power, in watts.
        ftp: Functional threshold power, in watts.

    Returns:
        ``(load, intensity)``, or None when any input is not positive.
    """
    if active_seconds <= 0 or normalized_power <= 0 or ftp <= 0:
        return None
    intensity = normalized_power / ftp
    return active_seconds / _SECONDS_PER_HOUR * intensity**2 * 100, intensity


def swim_load(active_seconds: float, distance: float, css: float) -> tuple[float, float] | None:
    """Compute the load from swim speed: ``hours * IF^3 * 100``.

    Args:
        active_seconds: Timer time of the activity, in seconds.
        distance: Distance swum, in meters.
        css: Critical swim speed as a pace, in seconds per 100 meters.

    Returns:
        ``(load, intensity)``, or None when any input is not positive.
    """
    if active_seconds <= 0 or distance <= 0 or css <= 0:
        return None
    intensity = (distance / active_seconds) / (100 / css)
    return active_seconds / _SECONDS_PER_HOUR * intensity**3 * 100, intensity


def pace_load(active_seconds: float, speed: float, threshold_pace: float) -> tuple[float, float] | None:
    """Compute the load from speed against threshold pace: ``hours * IF^2 * 100``.

    Args:
        active_seconds: Timer time of the activity, in seconds.
        speed: Speed, in meters per second (grade-adjusted where the sport uses it).
        threshold_pace: Threshold pace, in seconds per kilometer.

    Returns:
        ``(load, intensity)``, or None when any input is not positive.
    """
    if active_seconds <= 0 or speed <= 0 or threshold_pace <= 0:
        return None
    intensity = speed / (1000 / threshold_pace)
    return active_seconds / _SECONDS_PER_HOUR * intensity**2 * 100, intensity


def _hr_weight(hr: float, rest: float, max_hr: float, k: float) -> float:
    """Return the heart rate stress weight ``x * e^(k * x)`` of a heart rate."""
    x = min(max(hr - rest, 0.0) / (max_hr - rest), 1.0)
    return x * math.exp(k * x)


def _hrss(trimp: float, rest: float, max_hr: float, threshold_hr: float, k: float) -> tuple[float, None]:
    """Scale a TRIMP to the load of one hour at the threshold heart rate."""
    return trimp / (_SECONDS_PER_HOUR * _hr_weight(threshold_hr, rest, max_hr, k)) * 100, None


def _hr_thresholds_valid(rest: float, max_hr: float, threshold_hr: float) -> bool:
    """Return whether the heart rate thresholds can be used: ``max > rest`` and ``threshold > rest``."""
    return max_hr > rest and threshold_hr > rest


def hrss_from_histogram(
    hr_min_bpm: int,
    hr_seconds: Sequence[float],
    recorded_seconds: float,
    resting_hr: float,
    max_hr: float,
    threshold_hr: float,
    k: float,
    highest_hr: float | None,
    min_share: float,
) -> tuple[float, None] | None:
    """Compute the heart rate stress score of a recording from the seconds held at each bpm.

    The recorded time without a reading that counts is loaded at the mean rate of the seconds that do. A pause can be
    capped longer in the histogram than in the recorded time, so the seconds that count can exceed it: they are then
    loaded as they are, never scaled down.

    Args:
        hr_min_bpm: The bpm of the first histogram bin.
        hr_seconds: Seconds held at ``hr_min_bpm`` and each bpm above it.
        recorded_seconds: The time the recording holds, with a heart rate or not.
        resting_hr: Resting heart rate, in bpm.
        max_hr: Maximum heart rate, in bpm.
        threshold_hr: Lactate threshold heart rate, in bpm.
        k: Exponent of the weight, from ``HRSS_K_MALE`` or ``HRSS_K_FEMALE``.
        highest_hr: The highest heart rate that counts, in bpm, or None to count every bin.
        min_share: The smallest share of ``recorded_seconds`` that the seconds that count have to cover.

    Returns:
        ``(load, None)``, or None when ``max_hr <= resting_hr``, ``threshold_hr <= resting_hr``, no second
        counts, or those that do cover less than ``min_share`` of ``recorded_seconds``.
    """
    if not _hr_thresholds_valid(resting_hr, max_hr, threshold_hr):
        return None
    counted = [
        (hr, seconds)
        for hr, seconds in enumerate(hr_seconds, start=hr_min_bpm)
        if seconds > 0 and (highest_hr is None or hr <= highest_hr)
    ]
    counted_seconds = sum(seconds for _, seconds in counted)
    if counted_seconds <= 0 or counted_seconds < min_share * recorded_seconds:
        return None
    trimp = sum(seconds * _hr_weight(hr, resting_hr, max_hr, k) for hr, seconds in counted)
    return _hrss(trimp * max(recorded_seconds / counted_seconds, 1.0), resting_hr, max_hr, threshold_hr, k)


def hrss_from_average(
    active_seconds: float,
    average_hr: float,
    resting_hr: float,
    max_hr: float,
    threshold_hr: float,
    k: float,
    highest_hr: float | None,
) -> tuple[float, None] | None:
    """Compute the heart rate stress score from the average heart rate.

    Args:
        active_seconds: Timer time of the activity, in seconds.
        average_hr: Average heart rate, in bpm.
        resting_hr: Resting heart rate, in bpm.
        max_hr: Maximum heart rate, in bpm.
        threshold_hr: Lactate threshold heart rate, in bpm.
        k: Exponent of the weight, from ``HRSS_K_MALE`` or ``HRSS_K_FEMALE``.
        highest_hr: The highest heart rate that counts, in bpm, or None to count any.

    Returns:
        ``(load, None)``, or None when ``active_seconds <= 0``, ``max_hr <= resting_hr``,
        ``threshold_hr <= resting_hr`` or ``average_hr`` is above ``highest_hr``.
    """
    if active_seconds <= 0 or not _hr_thresholds_valid(resting_hr, max_hr, threshold_hr):
        return None
    if highest_hr is not None and average_hr > highest_hr:
        return None
    trimp = active_seconds * _hr_weight(average_hr, resting_hr, max_hr, k)
    return _hrss(trimp, resting_hr, max_hr, threshold_hr, k)


def usual_rate(hourly_loads: Collection[float]) -> float | None:
    """Compute the usual hourly load of a sport: the median of the hourly loads of its measured activities.

    Args:
        hourly_loads: The hourly load of each measured activity of the sport in the ``USUAL_WINDOW_DAYS`` days before
            the day it is computed for.

    Returns:
        The load per hour, or None with fewer than ``USUAL_MIN_ACTIVITIES`` activities.
    """
    return statistics.median(hourly_loads) if len(hourly_loads) >= constants.USUAL_MIN_ACTIVITIES else None


def rpe_rate(rpes: Sequence[int], hourly_loads: Sequence[float], rpe: int) -> float | None:
    """Compute the hourly load that goes with a perceived exertion, on the athlete's least-squares line.

    The line is ``hourly load = intercept + slope * rpe``, fitted over the activities that have both.

    Args:
        rpes: The perceived exertion of each activity of the ``USUAL_WINDOW_DAYS`` days before the day it is computed
            for that has one and a heart rate load from its samples.
        hourly_loads: The hourly heart rate load of each of them, in the same order.
        rpe: The perceived exertion to read the line at.

    Returns:
        The load per hour, or None with fewer than ``RPE_MIN_ACTIVITIES`` activities, with a single level of perceived
        exertion, with a slope that is not positive, or when the line is not above zero at ``rpe``.
    """
    # With a single level of perceived exertion there is no line: linear_regression would raise StatisticsError.
    if len(rpes) < constants.RPE_MIN_ACTIVITIES or len(set(rpes)) < 2:
        return None
    slope, intercept = statistics.linear_regression(rpes, hourly_loads)
    rate = intercept + slope * rpe
    return rate if slope > 0 and rate > 0 else None


def hourly_load(load: float, active_seconds: float) -> float:
    """Return the load per hour of an activity that lasted ``active_seconds``, which must be positive."""
    return load * _SECONDS_PER_HOUR / active_seconds


def load_at_rate(rate: float, active_seconds: float) -> float:
    """Return the load of ``active_seconds`` at a load per hour."""
    return rate * active_seconds / _SECONDS_PER_HOUR


def daily_series(daily_loads: Mapping[date, float], first_day: date, start: date, end: date) -> list[DayValues]:
    """Compute load, fitness, fatigue and form for each day of a window.

    Fitness and fatigue are exponential averages of the daily load, both 0 on the day before ``first_day``.
    The average runs from ``first_day`` (or ``start`` when earlier) so a window has the values of the full
    series. Form of a day is fitness minus fatigue of the previous day.

    Args:
        daily_loads: Total load by local date; a date without an entry has no load.
        first_day: First day with any load.
        start: First day of the window, inclusive.
        end: Last day of the window, inclusive.

    Returns:
        One entry per day in ``[start, end]``, oldest first; empty when ``end < start``.
    """
    series: list[DayValues] = []
    fitness = 0.0
    fatigue = 0.0
    day = min(first_day, start)
    while day <= end:
        load = daily_loads.get(day, 0.0)
        form = fitness - fatigue
        fitness += _FITNESS_RATE * (load - fitness)
        fatigue += _FATIGUE_RATE * (load - fatigue)
        if day >= start:
            series.append(DayValues(date=day, load=load, fitness=fitness, fatigue=fatigue, form=form))
        day += timedelta(days=1)
    return series


def _loads_through(daily_loads: Mapping[date, float], last: date, days: int) -> list[float]:
    """Return the load of each of the ``days`` days up to ``last``, oldest first."""
    return [daily_loads.get(last - timedelta(days=n), 0.0) for n in reversed(range(days))]


def _recorded_average(day: DayValues, first_day: date) -> float:
    """Return the fitness of a day as an average over the days since ``first_day`` only."""
    return day.fitness / (1 - math.exp(-((day.date - first_day).days + 1) / constants.FITNESS_DAYS))


def oldest_week_load_day(first_day: date | None, end: date) -> date:
    """Return the oldest day ``week_load`` reads for the same ``first_day`` and ``end``."""
    week_start = end - timedelta(days=constants.WEEK_DAYS)
    if first_day is None:
        return week_start
    return min(week_start, max(first_day, week_start - timedelta(days=constants.PREVIOUS_WEEKS * constants.WEEK_DAYS)))


def week_load(daily_loads: Mapping[date, float], first_day: date | None, end: date) -> WeekLoad:
    """Compare the load of the 7 days before ``end`` with the weeks before them.

    Args:
        daily_loads: Total load by local date; a date without an entry has no load.
        first_day: First day with any load, or None without one.
        end: The day after the 7 days.

    Returns:
        The load, its change from the average week and the load of each whole week before.
    """
    before = end - timedelta(days=constants.WEEK_DAYS + 1)
    load = sum(_loads_through(daily_loads, end - timedelta(days=1), constants.WEEK_DAYS))
    days = (before - oldest_week_load_day(first_day, end)).days + 1
    average = sum(_loads_through(daily_loads, before, days)) * constants.WEEK_DAYS / days if days else 0.0
    previous_loads = tuple(
        sum(_loads_through(daily_loads, before - timedelta(days=week * constants.WEEK_DAYS), constants.WEEK_DAYS))
        for week in reversed(range(days // constants.WEEK_DAYS))
    )
    return WeekLoad(
        load=load,
        change_percent=(load / average - 1) * 100 if days >= constants.WEEK_DAYS and average > 0 else None,
        previous_loads=previous_loads,
    )


def compared_trend_day(end: date) -> date:
    """Return the day ``load_trend`` compares with for the same ``end``, the oldest one whose average it gives away."""
    return end - timedelta(days=constants.TREND_DAYS + 1)


def load_trend(daily_loads: Mapping[date, float], first_day: date | None, end: date) -> LoadTrend:
    """Compute the trend of the long-term average, without the bias of its start at 0.

    Args:
        daily_loads: Total load by local date; a date without an entry has no load.
        first_day: First day with any load, or None without one.
        end: The day of the average; the change stops at the day before, as ``end`` may not be over.

    Returns:
        The change and the average, or None for both with too little history or too few days with a load.
    """
    yesterday = end - timedelta(days=1)
    compared = compared_trend_day(end)
    if first_day is None or first_day > end - timedelta(days=constants.FITNESS_DAYS):
        return LoadTrend(change_percent=None, average_load=None)
    # In the first weeks after a long break the compared average is close to 0, and the change from it huge.
    loaded_days = [
        sum(load > 0 for load in _loads_through(daily_loads, day, constants.FITNESS_DAYS))
        for day in (compared, yesterday)
    ]
    if min(loaded_days) < constants.TREND_MIN_LOADED_DAYS:
        return LoadTrend(change_percent=None, average_load=None)
    series = daily_series(daily_loads, first_day, compared, end)
    before, latest, last = (_recorded_average(day, first_day) for day in (series[0], series[-2], series[-1]))
    return LoadTrend(change_percent=(latest / before - 1) * 100, average_load=last)
