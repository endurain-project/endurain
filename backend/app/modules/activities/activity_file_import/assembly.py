"""Assemble the activities a file holds from its :class:`~modules.activities.activity_file_import.recording.Recording`.

One assembly serves every format: each session of a recording becomes one parsed activity. The device's own totals win
wherever the file carries them; a value the file leaves out is computed from the samples with the shared math in
``computation``. The module is pure: it reads the recording and builds the parsed activities, with no
logging, no database and no provider.
"""

import bisect
import dataclasses
import itertools
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import core.exceptions as core_exceptions
import core.sanitization as core_sanitization
import core.timezone as core_timezone
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_file_import.cleaning as activity_file_import_cleaning
import modules.activities.activity_file_import.recording as activity_file_import_recording
import modules.activities.activity_lengths.contracts as activity_lengths_contracts
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.computation as activities_computation

#: The sport name FIT gives a lap-swimming session, whose working time comes from its lengths or split summaries.
_LAP_SWIMMING = "lap_swimming"

#: The ``length_type`` of a length swum, the others being rests.
_SWUM = "active"

#: The unit a pool is measured in, by the name FIT gives it.
_POOL_LENGTH_UNITS = {
    "metric": activity_constants.PoolLengthUnit.METRES,
    "statute": activity_constants.PoolLengthUnit.YARDS,
}

#: The strokes by the name FIT gives them.
_SWIM_STROKES = {stroke.value: stroke for stroke in activity_constants.SwimStroke}

#: The longest name, tracker manufacturer and tracker model an activity holds.
_MAX_TEXT_LENGTH = 250

#: The name of a multisport activity the file and the caller leave unnamed.
_MULTISPORT_NAME = activity_constants.set_activity_name_based_on_activity_type(
    activity_constants.ActivityType.MULTISPORT.stored
)

#: The fewest sessions a multisport file needs to become a parent with legs.
_MIN_LEGS = 2

#: The FIT split type of a rest interval.
_REST_SPLIT = "interval_rest"


@dataclass(frozen=True, slots=True)
class _Elevation:
    """A session's altitude samples smoothed over time, with the gain and loss counted at each, computed once.

    The hysteresis runs once over the whole session, so any lap's gain is the sum of its samples' gains and the laps add
    up to the session's gain.

    Attributes:
        rows: The index of each sample that has an altitude, ascending.
        times: Their times, each cut to its whole second, the time the smoothing reads.
        smoothed: Their altitude smoothed over time, in metres.
        gains: The gain counted at each, in metres.
        losses: The loss counted at each, in metres.
    """

    rows: list[int]
    times: list[datetime]
    smoothed: list[float]
    gains: list[float]
    losses: list[float]

    def over(self, first: int, stop: int) -> tuple[float, float] | None:
        """Return the gain and loss of the samples from row ``first`` up to, not including, row ``stop``.

        A lap reads the same rows its other statistics read, so laps that do not overlap partition the session's gain
        and loss.

        Args:
            first: The index of the lap's first sample.
            stop: The index where the lap's samples end.

        Returns:
            The (gain, loss) in metres; ``None`` when no sample in the range has an altitude.
        """
        low, high = bisect.bisect_left(self.rows, first), bisect.bisect_left(self.rows, stop)
        if low >= high:
            return None
        return sum(self.gains[low:high]), sum(self.losses[low:high])


def _elevation_of(samples: activity_file_import_recording.Samples) -> _Elevation:
    """Smooth a session's altitude over time and count its gain and loss at each sample.

    Args:
        samples: The session's samples, in time order.

    Returns:
        The session's elevation; empty lists when no sample has an altitude.
    """
    rows = [i for i, altitude in enumerate(samples.altitude) if altitude is not None]
    times = [core_timezone.to_utc_second(samples.time[i]) for i in rows]
    altitudes = [altitude for altitude in samples.altitude if altitude is not None]
    smoothed = activities_computation.smooth_elevation([time.timestamp() for time in times], altitudes)
    gains, losses = activities_computation.elevation_steps(smoothed)
    return _Elevation(rows=rows, times=times, smoothed=smoothed, gains=gains, losses=losses)


@dataclass(frozen=True, slots=True)
class _Streams:
    """The series of one session that its analysis reads, besides the sample table itself.

    Attributes:
        start_position: The ``(latitude, longitude)`` of the first positioned sample; ``None`` without a position.
        elevation: The altitude smoothed over time, with the gain and loss counted at each sample.
        step_speed: The measured speed of the step ending at each of the session's samples, the device's when it
            recorded any; ``None`` where a sample has none.
        sample_speed: The speed that decides whether each sample is moving: ``step_speed`` for a device speed, else the
            lower of the step's and the straight-line speed over a window around it.
        speed_samples: The speed each sample is stored with: the device's, else derived from positions, where the
            first positioned sample after a break holds 0; ``None`` where the sample has no speed.
        peak_speed: The speed the maximum speed is read from: the device's as recorded, else ``step_speed`` with the
            steps that are not moving at 0, so GPS jitter at a stop sets no maximum.
        step_length: The geodesic distance of each sample from the previous positioned sample of its run, measured once
            when the speeds or the distance are derived from positions; empty when the device recorded both.
    """

    start_position: tuple[float, float] | None
    elevation: _Elevation
    step_speed: list[float | None]
    sample_speed: list[float | None]
    speed_samples: list[float | None]
    peak_speed: list[float | None]
    step_length: list[float]


def _breaks(session: activity_file_import_recording.Session) -> frozenset[int]:
    """Return the samples where a new run of recording starts: after a device pause or a long gap in the clock.

    Args:
        session: The session.

    Returns:
        The sample indexes that start a run.
    """
    times = session.samples.time
    threshold = activities_computation.pause_threshold_seconds(list(times))
    starts = {i for i in range(1, len(times)) if (times[i] - times[i - 1]).total_seconds() > threshold}
    for pause in session.pauses:
        resumed = bisect.bisect_left(times, pause.end)
        if 0 < resumed < len(times):
            starts.add(resumed)
    return frozenset(starts)


def _derived_speed(
    samples: activity_file_import_recording.Samples, breaks: frozenset[int], lengths: Sequence[float]
) -> tuple[list[float | None], list[float | None]]:
    """Derive speed from consecutive positioned samples, over the real time between them.

    Cleaning merges equal times, so each sample's clock is past the previous one's. The first positioned sample after a
    break gets a 0 placeholder in the stored speed; only the real measurements are in the measured speed.

    Args:
        samples: The session's samples.
        breaks: The samples that start a run.
        lengths: The geodesic distance of each sample from the previous positioned sample of its run.

    Returns:
        The speed at each sample, 0 for a placeholder and ``None`` without a position, and the measured speed at each
        sample, ``None`` for the placeholders and the samples without a position.
    """
    stored: list[float | None] = [None] * len(samples.time)
    measured: list[float | None] = [None] * len(samples.time)
    # The previous positioned sample of the run; ``lengths`` measures each step from it.
    previous: int | None = None
    for i, (time, lat, lon) in enumerate(zip(samples.time, samples.lat, samples.lon, strict=True)):
        if i in breaks:
            previous = None
        if lat is None or lon is None:
            continue
        if previous is None:
            stored[i] = 0
        else:
            stored[i] = measured[i] = activities_computation.calculate_step_speed(
                samples.time[previous], time, lengths[i]
            )
        previous = i
    return stored, measured


def _build_streams(session: activity_file_import_recording.Session) -> _Streams:
    """Read the series a session's analysis needs from its sample table.

    Args:
        session: The session.

    Returns:
        The series; the speed is the device's when the session has one above 0, else derived from positions.
    """
    samples = session.samples
    start_position = next(
        ((lat, lon) for lat, lon in zip(samples.lat, samples.lon, strict=True) if lat is not None and lon is not None),
        None,
    )
    elevation = _elevation_of(samples)
    breaks = _breaks(session)
    # A speed that never leaves 0 is a device that did not measure it.
    has_speed = any(samples.speed)
    # Every position-derived value reads the step lengths; a device that recorded speed and a distance needs none.
    recorded = [value for value in samples.distance if value is not None]
    if has_speed and recorded and recorded[-1]:
        step_length: list[float] = []
    else:
        step_length = activities_computation.step_distances(samples.lat, samples.lon, breaks)
    if has_speed:
        step_speed = list(samples.speed)
        return _Streams(
            start_position=start_position,
            elevation=elevation,
            step_speed=step_speed,
            sample_speed=step_speed,
            speed_samples=step_speed,
            peak_speed=step_speed,
            step_length=step_length,
        )
    speed_samples, step_speed = _derived_speed(samples, breaks, step_length)
    # A sample moves when both its last second and the distance covered over a window around it are fast enough:
    # GPS jitter at a stop makes each step fast but covers no distance, a window alone blurs a clean stop, and a
    # sub-second step alone can be 0 between two fixes of the same position.
    seconds = [time.timestamp() for time in samples.time]
    trailing = activities_computation.trailing_speeds(seconds, samples.lat, samples.lon, breaks)
    window_speed = activities_computation.displacement_speeds(seconds, samples.lat, samples.lon, breaks)
    sample_speed = [
        None if step is None or window is None else min(step, window)
        for step, window in zip(trailing, window_speed, strict=True)
    ]
    floor = _moving_speed_minimum(session)
    peak_speed = [
        None if step is None else step if moving is None or moving >= floor else 0.0
        for step, moving in zip(step_speed, sample_speed, strict=True)
    ]
    return _Streams(
        start_position=start_position,
        elevation=elevation,
        step_speed=step_speed,
        sample_speed=sample_speed,
        speed_samples=speed_samples,
        peak_speed=peak_speed,
        step_length=step_length,
    )


def _millis_since(start: datetime, time: datetime) -> int:
    """Return the milliseconds from ``start`` to ``time``, cut to the whole millisecond.

    The cut is a floor, so the whole second of ``start + offset`` is the second a waypoint stamped from ``time`` has.

    Args:
        start: The activity's start, whole seconds, timezone-aware UTC.
        time: A sample's time, timezone-aware UTC.

    Returns:
        The offset, negative for a sample before the start.
    """
    delta = time - start
    return (delta.days * 86400 + delta.seconds) * 1000 + delta.microseconds // 1000


def _channel(values: Iterable[float | None]) -> list[float | None] | None:
    """Return a channel's values, or ``None`` when no sample has one.

    Args:
        values: The channel's value at each sample.

    Returns:
        The values, or ``None`` when every one is ``None``.
    """
    channel: list[float | None] = list(values)
    return channel if any(value is not None for value in channel) else None


def _smoothed_altitude(samples: activity_file_import_recording.Samples, elevation: _Elevation) -> list[float | None]:
    """Return the altitude column smoothed over time.

    Args:
        samples: The session's samples.
        elevation: The session's smoothed altitude.

    Returns:
        The smoothed altitude at each sample, ``None`` where the sample has none.
    """
    column: list[float | None] = [None] * len(samples.time)
    for row, altitude in zip(elevation.rows, elevation.smoothed, strict=True):
        column[row] = altitude
    return column


def _build_samples(
    session: activity_file_import_recording.Session,
    streams: _Streams,
    start: datetime,
    *,
    step_cadence: bool,
    distance: float,
    threshold: float,
) -> activity_streams_contracts.ParsedSamples | None:
    """Cut a session's sample table into the columnar samples.

    Elevation is the smoothed series, cadence on foot is in steps per minute rounded to a whole number, speed is the
    device's else the one derived from positions, and a position needs both coordinates. A heart rate the cleaning
    dropped is ``None``. The distance is the running total of what each sample adds, as the session's laps measure it,
    so it starts at 0 and ends at the session's distance; a session that covers none, or whose samples cover none,
    has no distance channel.

    Args:
        session: The cleaned session.
        streams: The session's analysis series, which carry the speed to store.
        start: The activity's start, whole seconds, timezone-aware UTC.
        step_cadence: Whether the session's cadence is a single leg's rate, doubled to steps per minute.
        distance: The session's distance in metres.
        threshold: The session's pause threshold in seconds.

    Returns:
        The samples, or ``None`` when no sample has a value on any channel.
    """
    samples = session.samples
    positioned = [lat is not None and lon is not None for lat, lon in zip(samples.lat, samples.lon, strict=True)]
    latitude = _channel(
        lat if has_position else None for lat, has_position in zip(samples.lat, positioned, strict=True)
    )
    longitude = _channel(
        lon if has_position else None for lon, has_position in zip(samples.lon, positioned, strict=True)
    )
    cadence = _channel(
        None if value is None else round(value * 2) if step_cadence else value for value in samples.cadence
    )
    parsed = activity_streams_contracts.ParsedSamples(
        offsets_ms=[_millis_since(start, time) for time in samples.time],
        latitude=latitude,
        longitude=longitude,
        elevation=_channel(_smoothed_altitude(samples, streams.elevation)),
        heart_rate=_channel(samples.heart_rate),
        power=_channel(samples.power),
        cadence=cadence,
        speed=_channel(streams.speed_samples),
        temperature=_channel(samples.temperature),
        distance=_distance_channel(session, streams, distance, threshold),
    )
    has_values = any(getattr(parsed, name) is not None for name in activity_streams_constants.SAMPLE_CHANNELS)
    return parsed if has_values else None


def _distance_channel(
    session: activity_file_import_recording.Session, streams: _Streams, distance: float, threshold: float
) -> list[float | None] | None:
    """Return each sample's distance from the session's start, scaled to end at the session's distance.

    Args:
        session: The cleaned session.
        streams: The session's analysis series.
        distance: The session's distance in metres.
        threshold: The session's pause threshold in seconds.

    Returns:
        The running total of what each sample adds, or ``None`` when the session or its samples cover no distance.
    """
    if not distance or not len(session.samples):
        return None
    steps = _scaled_step_distances(session, streams, distance, threshold)
    if not any(steps):
        return None
    return list(itertools.accumulate(steps))


def _elapsed(session: activity_file_import_recording.Session) -> float:
    """Return a session's elapsed seconds: the device's, else from the start to the last sample.

    Args:
        session: The session.

    Returns:
        The elapsed seconds.
    """
    if session.summary.total_elapsed_time is not None:
        return session.summary.total_elapsed_time
    if not len(session.samples):
        return 0.0
    return max((session.samples.time[-1] - session.start_time).total_seconds(), 0.0)


def _timer_time(
    session: activity_file_import_recording.Session, streams: _Streams, elapsed: float, threshold: float
) -> float:
    """Return a session's timed seconds: the device's, else the sum of its laps' timers, else the moving time.

    Args:
        session: The session.
        streams: The session's streams.
        elapsed: The session's elapsed seconds.
        threshold: The pause threshold in seconds.

    Returns:
        The timed seconds; the elapsed seconds when nothing else gives a positive time. A device time of 0 for a
        session with samples is missing, not a real duration.
    """
    if session.summary.total_timer_time:
        return session.summary.total_timer_time
    if session.summary.total_elapsed_time:
        return session.summary.total_elapsed_time
    lap_timers = sum(lap.total_timer_time or 0.0 for lap in session.laps) if session.laps_add_up else 0.0
    if lap_timers > 0:
        return lap_timers
    moving = activities_computation.moving_time(
        [time.timestamp() for time in session.samples.time],
        streams.sample_speed,
        threshold,
        min_speed=_moving_speed_minimum(session),
    )
    return moving if moving > 0 else elapsed


def _moving_speed_minimum(session: activity_file_import_recording.Session) -> float:
    """Return the slowest speed that is moving in a session's sport.

    Args:
        session: The session.

    Returns:
        The speed in m/s: lower on water, where swimmers and paddlers go slower than on land.
    """
    if activity_file_import_cleaning.is_water_sport(session.sport):
        return activities_computation.MOVING_SPEED_MINIMUM_ON_WATER
    return activities_computation.MOVING_SPEED_MINIMUM


def _distance(
    session: activity_file_import_recording.Session,
    streams: _Streams,
    timer: float,
    threshold: float,
    *,
    laps_first: bool,
) -> float:
    """Return a session's distance in metres.

    Args:
        session: The session.
        streams: The session's streams.
        timer: The session's timed seconds.
        threshold: The pause threshold in seconds.
        laps_first: Whether the sum of the laps' distances comes before the last distance sample: a TCX trackpoint's
            distance may restart with each lap or start where an earlier activity ended, the laps' totals do not.

    Returns:
        The device's distance, else the last distance sample, else the sum of the laps' distances, else the geodesic
        length of the moving steps of the position runs, else the average speed times the timer; ``0.0`` when none
        gives one.
    """
    if session.summary.distance:
        return session.summary.distance
    lap_distance = sum(lap.total_distance or 0.0 for lap in session.laps) if session.laps_add_up else 0.0
    if lap_distance and laps_first:
        return lap_distance
    recorded = [value for value in session.samples.distance if value is not None]
    if recorded and recorded[-1]:
        return recorded[-1]
    if lap_distance:
        return lap_distance
    samples = session.samples
    walked = activities_computation.moving_distance(
        [time.timestamp() for time in samples.time],
        samples.lat,
        samples.lon,
        streams.step_length,
        streams.sample_speed,
        threshold,
        _breaks(session),
        min_speed=_moving_speed_minimum(session),
    )
    if walked:
        return walked
    if session.summary.avg_speed and timer:
        return session.summary.avg_speed * timer
    return 0.0


def _active_time(session: activity_file_import_recording.Session, distance: float, timer: float) -> float:
    """Return the seconds a pace is measured over: a lap swimmer's working time, else the timer.

    Args:
        session: The session.
        distance: The session's distance in metres.
        timer: The session's timed seconds.

    Returns:
        The seconds from the pool lengths or, when they carry none, the split summaries; the timer otherwise.
    """
    if not distance or session.sport != _LAP_SWIMMING:
        return timer
    in_lengths = sum(length.total_timer_time or 0.0 for length in session.lengths if length.length_type == _SWUM)
    in_splits = sum(
        split.total_timer_time or 0.0 for split in session.split_summaries if split.split_type != _REST_SPLIT
    )
    return in_lengths or in_splits or timer


def _timezone_from_offset(offset_seconds: int, reference_date: datetime, athlete_timezone: str) -> str:
    """Name the timezone of a GPS-less session that reports a UTC offset.

    The athlete's own zone wins when it agrees with the recorded offset, because an offset is not a timezone and a
    fixed-offset name would ignore daylight saving; otherwise the device's offset is the better evidence of where the
    athlete was.

    Args:
        offset_seconds: The UTC offset the file reports, in seconds.
        reference_date: The instant the offset was observed at.
        athlete_timezone: The owner's configured IANA timezone.

    Returns:
        An IANA timezone name.
    """
    try:
        athlete_offset = reference_date.astimezone(ZoneInfo(athlete_timezone)).utcoffset()
    except ValueError, KeyError:
        athlete_offset = None
    if athlete_offset is not None and athlete_offset.total_seconds() == offset_seconds:
        return athlete_timezone
    return _find_timezone_name(offset_seconds, reference_date) or athlete_timezone


def _find_timezone_name(offset_seconds: int, reference_date: datetime) -> str | None:
    """Name a timezone for a bare UTC offset.

    A fixed-offset ``Etc/GMT`` zone is preferred because it encodes exactly what the device said; an offset that is not
    a whole number of hours falls back to the first zone, in sorted order, that has it on the reference date.

    Args:
        offset_seconds: The UTC offset, in seconds.
        reference_date: The instant the offset was observed at.

    Returns:
        An IANA timezone name, or ``None`` when no zone has the offset.
    """
    if offset_seconds % 3600 == 0:
        hours = offset_seconds // 3600
        if -12 <= hours <= 14:
            # POSIX-style inverted sign: Etc/GMT-9 is UTC+9.
            candidate = f"Etc/GMT{-hours:+d}" if hours != 0 else "UTC"
            if candidate == "UTC" or candidate in core_timezone.known_names():
                return candidate
    for name in core_timezone.known_names_sorted():
        offset = reference_date.astimezone(ZoneInfo(name)).utcoffset()
        if offset is not None and offset.total_seconds() == offset_seconds:
            return name
    return None


def _timezone(
    recording: activity_file_import_recording.Recording,
    session: activity_file_import_recording.Session,
    activity_type: int,
    streams: _Streams,
    default_timezone: str,
) -> str:
    """Resolve the timezone a session was recorded in.

    Args:
        recording: The recording.
        session: The session.
        activity_type: The session's activity type.
        streams: The session's streams.
        default_timezone: The owner's timezone, used when the file yields none.

    Returns:
        A virtual activity keeps the default; otherwise the first position's zone, else the device's UTC offset
        (the ``activity`` message's before the ``device_settings`` one), else the default.
    """
    if activity_type in activity_constants.VIRTUAL_ACTIVITY_TYPES:
        return default_timezone
    if streams.start_position:
        return core_timezone.from_lat_lon(*streams.start_position, default_timezone)
    local, device = recording.local_time_offset, recording.device_time_offset
    # Some writers set the local timestamp equal to the UTC one when the zone is unknown, so a 0 yields to a device
    # offset.
    if local is not None and (local != 0 or not device):
        return _timezone_from_offset(local, session.start_time, default_timezone)
    if device:
        return _timezone_from_offset(device, session.start_time, default_timezone)
    return default_timezone


def _sampled_mean(times: Sequence[datetime], values: Sequence[float | None], threshold: float) -> float | None:
    """Average samples by the time each holds until the next, a pause weighing no more than ``threshold``.

    Args:
        times: The samples' times.
        values: The samples' values, ``None`` where the channel has none.
        threshold: The pause threshold in seconds.

    Returns:
        The time-weighted mean; ``None`` when no sample has a value.
    """
    return activities_computation.time_weighted_mean([time.timestamp() for time in times], values, threshold)


def _sampled_normalized_power(
    times: Sequence[datetime], values: Sequence[float | None], threshold: float
) -> float | None:
    """Compute the normalized power of samples, a pause being left out beyond ``threshold``.

    Args:
        times: The samples' times.
        values: The samples' power, ``None`` where the channel has none.
        threshold: The pause threshold in seconds.

    Returns:
        The normalized power; ``None`` when fewer than 30 seconds of power exist.
    """
    return activities_computation.normalized_power([time.timestamp() for time in times], values, threshold)


def _present_max(values: Iterable[float | None]) -> float | None:
    """Return the largest value that exists.

    Args:
        values: The samples' values, ``None`` where the channel has none.

    Returns:
        The largest value; ``None`` when none exists.
    """
    present = [value for value in values if value is not None]
    return max(present) if present else None


def _heart_rate(session: activity_file_import_recording.Session, threshold: float) -> tuple[int | None, int | None]:
    """Return a session's average and maximum heart rate.

    Args:
        session: The session.
        threshold: The pause threshold in seconds.

    Returns:
        The device's values, with a missing or zero one computed from the samples (a zero is a dropout and is already
        left out of them).
    """
    samples = session.samples
    # A device's 0 is a dropout like a sample's.
    avg, peak = session.summary.avg_heart_rate or None, session.summary.max_heart_rate or None
    if avg is None:
        sampled_avg = _sampled_mean(samples.time, samples.heart_rate, threshold)
        avg = round(sampled_avg) if sampled_avg is not None else None
    if peak is None:
        sampled_max = _present_max(samples.heart_rate)
        peak = round(sampled_max) if sampled_max is not None else None
    return avg, peak


def _power(
    session: activity_file_import_recording.Session, threshold: float
) -> tuple[int | None, int | None, int | None]:
    """Return a session's average, maximum and normalized power.

    Args:
        session: The session.
        threshold: The pause threshold in seconds.

    Returns:
        The device's values, with a missing or zero one computed from the samples; a zero reading in the samples is a
        real power and is stored as 0.
    """
    samples = session.samples
    # A device's 0 is a power meter that was not there; the samples decide.
    avg: float | None = session.summary.avg_power or None
    peak: float | None = session.summary.max_power or None
    normalized: float | None = session.summary.normalized_power or None
    if avg is None:
        avg = _sampled_mean(samples.time, samples.power, threshold)
    if peak is None:
        peak = _present_max(samples.power)
    if normalized is None:
        normalized = _sampled_normalized_power(samples.time, samples.power, threshold)
    return (
        round(avg) if avg is not None else None,
        round(peak) if peak is not None else None,
        round(normalized) if normalized is not None else None,
    )


def _cadence_stat(
    summary_value: float | None, fraction: float | None, sampled: float | None, step_cadence: bool
) -> int | None:
    """Return one cadence statistic in the unit the activity stores.

    Args:
        summary_value: The device's whole-number value, or ``None``.
        fraction: The device's fractional part.
        sampled: The value computed from the samples, ``None`` when there are none.
        step_cadence: Whether the activity is on foot, its cadence stored as steps per minute.

    Returns:
        The device's value when it is not zero, else the sampled one; doubled for an activity on foot.
    """
    value = summary_value
    if not value and sampled is not None:
        value, fraction = sampled, None
    if step_cadence:
        return activities_computation.double_step_cadence(value, fraction)
    return round(value) if value is not None else None


def _moving_cadence(times: Sequence[datetime], values: Sequence[float | None], threshold: float) -> float | None:
    """Average cadence samples, leaving out the zeros of a rider or runner who was not pedalling or stepping.

    Args:
        times: The samples' times.
        values: The samples' cadence, ``None`` where there is none.
        threshold: The pause threshold in seconds.

    Returns:
        The time-weighted mean of the non-zero samples; ``None`` when there are none.
    """
    return _sampled_mean(times, [value if value else None for value in values], threshold)


def _cadence(
    session: activity_file_import_recording.Session, step_cadence: bool, threshold: float
) -> tuple[int | None, int | None]:
    """Return a session's average and maximum cadence.

    Args:
        session: The session, its samples in the device's native cadence unit.
        step_cadence: Whether the activity is on foot, its cadence stored as steps per minute.
        threshold: The pause threshold in seconds.

    Returns:
        The device's values, with a missing or zero one computed from the samples; steps per minute on foot.
    """
    summary, samples = session.summary, session.samples
    return (
        _cadence_stat(
            summary.avg_cadence,
            summary.avg_fractional_cadence,
            _moving_cadence(samples.time, samples.cadence, threshold),
            step_cadence,
        ),
        _cadence_stat(summary.max_cadence, summary.max_fractional_cadence, _present_max(samples.cadence), step_cadence),
    )


def _elevation(session: activity_file_import_recording.Session, streams: _Streams) -> tuple[int | None, int | None]:
    """Return a session's elevation gain and loss in metres.

    Args:
        session: The session.
        streams: The session's streams.

    Returns:
        The device's values, with a missing one computed from the altitude samples: smoothed over time, then counted
        with a hysteresis.
    """
    gain, loss = session.summary.total_ascent, session.summary.total_descent
    if (gain is None or loss is None) and streams.elevation.rows:
        # A computed 0 m on a flat ride is a real value, not missing data.
        if gain is None:
            gain = round(sum(streams.elevation.gains))
        if loss is None:
            loss = round(sum(streams.elevation.losses))
    return gain, loss


def _max_speed(
    samples: activity_file_import_recording.Samples, speeds: Sequence[float | None], threshold: float
) -> float | None:
    """Return the best 5 s window mean of measured speeds, over the samples' own times.

    A sample with neither a position nor a speed (its fix dropped by cleaning, or a sensor-only row) is left out, so
    the step across it keeps its full time; a sample with a position but no speed starts a new run, as a placeholder.

    Args:
        samples: The samples.
        speeds: The measured speed at each sample, ``None`` where it has none.
        threshold: The pause threshold in seconds.

    Returns:
        The maximum speed in m/s; ``None`` when there is no measured speed.
    """
    rows = [
        row
        for row, speed in enumerate(speeds)
        if speed is not None or (samples.lat[row] is not None and samples.lon[row] is not None)
    ]
    return activities_computation.rolling_max_speed(
        [samples.time[row].timestamp() for row in rows], [speeds[row] for row in rows], threshold
    )


def _pace(seconds_per_metre: float | None) -> float | None:
    """Return a pace, or ``None`` for none or one slower than :data:`~recording.MAX_PACE`.

    Args:
        seconds_per_metre: The pace.

    Returns:
        The pace when it is a pace a session can hold.
    """
    if not seconds_per_metre or seconds_per_metre > activity_file_import_recording.MAX_PACE:
        return None
    return seconds_per_metre


def _pace_of(speed: float | None) -> float | None:
    """Return the pace of a speed in metres per second, ``None`` for none or one too slow to give a pace.

    Args:
        speed: The speed.

    Returns:
        Its pace in seconds per metre.
    """
    return _pace(1 / speed) if speed else None


def _speeds(
    session: activity_file_import_recording.Session,
    streams: _Streams,
    distance: float,
    pace: float | None,
    threshold: float,
) -> tuple[float | None, float | None]:
    """Return a session's average and maximum speed in metres per second.

    Args:
        session: The session.
        streams: The session's streams.
        distance: The session's distance in metres.
        pace: The session's pace in seconds per metre.
        threshold: The pause threshold in seconds.

    Returns:
        The device's values, a device 0 counting as missing as it does for heart rate and power; otherwise the
        average is the inverse of the pace and the maximum is the best 5 s window mean of the measured speed samples.
        Both are ``None`` without a distance.
    """
    if not distance:
        # A device writes an average speed of 0 for a session that covers no distance (strength, HIIT).
        return None, None
    avg, peak = session.summary.avg_speed or None, session.summary.max_speed or None
    if avg is None and pace:
        avg = 1 / pace
    if peak is None:
        # Over the samples' own times, as the laps do: the stream's stamps drop the sub-second part.
        peak = _max_speed(session.samples, streams.peak_speed, threshold) or None
    return avg, peak


def _lap_window(session: activity_file_import_recording.Session, index: int) -> tuple[datetime, float]:
    """Return a device lap's start and elapsed seconds.

    Args:
        session: The session.
        index: The lap's position.

    Returns:
        The lap's start and the device's elapsed seconds; without them the time to the next lap's start (the last lap
        to the last sample), else the lap's timer.
    """
    lap = session.laps[index]
    if lap.total_elapsed_time is not None:
        return lap.start_time, lap.total_elapsed_time
    following = session.laps[index + 1].start_time if index + 1 < len(session.laps) else None
    end = following or (session.samples.time[-1] if len(session.samples) else None)
    if end is not None and end > lap.start_time:
        return lap.start_time, (end - lap.start_time).total_seconds()
    return lap.start_time, lap.total_timer_time or 0.0


@dataclass(frozen=True, slots=True)
class _LapSamples:
    """What a lap's own samples say, for the statistics its device message leaves out.

    Attributes:
        avg_hr: Average heart rate, time-weighted.
        max_hr: Maximum heart rate.
        avg_cad: Average cadence as stored (steps per minute on foot).
        max_cad: Maximum cadence as stored.
        avg_power: Average power.
        max_power: Maximum power.
        normalized_power: Normalized power.
        max_speed: Highest 5 s window mean of the device speed.
        start: Latitude and longitude of the first positioned sample.
        end: Latitude and longitude of the last positioned sample.
    """

    avg_hr: int | None
    max_hr: int | None
    avg_cad: int | None
    max_cad: int | None
    avg_power: int | None
    max_power: int | None
    normalized_power: int | None
    max_speed: float | None
    start: tuple[float | None, float | None]
    end: tuple[float | None, float | None]


def _mean_of_lap(
    window: activity_file_import_recording.Samples,
    values: Sequence[float | None],
    until: datetime | None,
    threshold: float,
) -> float | None:
    """Average a lap's samples, the last one holding until the first sample after the lap.

    Args:
        window: The samples inside the lap.
        values: One channel of the window.
        until: The time of the first sample after the lap, ``None`` when the lap ends the session.
        threshold: The pause threshold in seconds.

    Returns:
        The time-weighted mean; ``None`` when no sample has a value.
    """
    if until is None:
        return _sampled_mean(window.time, values, threshold)
    return _sampled_mean((*window.time, until), (*values, None), threshold)


def _sampled_lap(
    window: activity_file_import_recording.Samples, until: datetime | None, step_cadence: bool, threshold: float
) -> _LapSamples:
    """Compute a lap's statistics from the samples inside it.

    Args:
        window: The samples inside the lap.
        until: The time of the first sample after the lap, ``None`` when the lap ends the session.
        step_cadence: Whether the activity is on foot, its cadence stored as steps per minute.
        threshold: The pause threshold in seconds.

    Returns:
        The statistics; ``None`` where the lap has no samples of the channel.
    """
    avg_hr = _mean_of_lap(window, window.heart_rate, until, threshold)
    max_hr = _present_max(window.heart_rate)
    avg_cad = _mean_of_lap(window, [value or None for value in window.cadence], until, threshold)
    max_cad = _present_max(window.cadence)
    avg_power = _mean_of_lap(window, window.power, until, threshold)
    max_power = _present_max(window.power)
    normalized_power = _sampled_normalized_power(window.time, window.power, threshold)
    max_speed = _max_speed(window, window.speed, threshold)
    positions = [(lat, lon) for lat, lon in zip(window.lat, window.lon, strict=True) if lat is not None]
    return _LapSamples(
        avg_hr=round(avg_hr) if avg_hr is not None else None,
        max_hr=round(max_hr) if max_hr is not None else None,
        avg_cad=_cadence_stat(None, None, avg_cad, step_cadence),
        max_cad=_cadence_stat(None, None, max_cad, step_cadence),
        avg_power=round(avg_power) if avg_power is not None else None,
        max_power=round(max_power) if max_power is not None else None,
        normalized_power=round(normalized_power) if normalized_power is not None else None,
        max_speed=max_speed,
        start=positions[0] if positions else (None, None),
        end=positions[-1] if positions else (None, None),
    )


def _first[T](device: T | None, sampled: T | None) -> T | None:
    """Return the device's value, else the one computed from the samples.

    Args:
        device: The value the device reported, ``None`` when it left it out.
        sampled: The value computed from the samples.

    Returns:
        The device's value unless it is ``None``, a genuine 0 included.
    """
    return device if device is not None else sampled


def _lap_speed(lap: activity_file_import_recording.Lap) -> tuple[float | None, float | None]:
    """Return a device lap's average and maximum speed in metres per second.

    Args:
        lap: The lap.

    Returns:
        The device's speeds; the average falls back to the lap's distance over its timer.
    """
    avg = lap.avg_speed
    if not avg and lap.total_distance and lap.total_timer_time:
        avg = lap.total_distance / lap.total_timer_time
    # A speed of 0 carries no pace, so it is stored as missing.
    return avg or None, lap.max_speed or None


@dataclass(slots=True)
class _DeviceLapSource:
    """What a session's device laps read their missing statistics from, shared by every lap of the session.

    Attributes:
        session: The session.
        streams: The session's streams.
        measured: The session's samples with the speed the maximum speed is read from, as automatic laps read it.
        distance: The session's distance in metres, which a lap's distance from the samples is scaled to.
        step_cadence: Whether the activity is on foot, its cadence stored as steps per minute.
        threshold: The session's pause threshold in seconds.
        sampled: What the samples of each window already said, so a window shared by laps is read once.
        distances: The distance each sample adds, scaled to the session's distance; computed for the first lap that
            needs it.
    """

    session: activity_file_import_recording.Session
    streams: _Streams
    measured: activity_file_import_recording.Samples
    distance: float
    step_cadence: bool
    threshold: float
    sampled: dict[tuple[int, int], _LapSamples] = dataclasses.field(default_factory=dict)
    distances: list[float] | None = None

    def lap_samples(self, first: int, stop: int) -> _LapSamples:
        """Return what the samples of a window say.

        Args:
            first: The index of the window's first sample.
            stop: The index where the window ends.

        Returns:
            The window's statistics.
        """
        if (first, stop) not in self.sampled:
            times = self.session.samples.time
            until = times[stop] if stop < len(times) else None
            self.sampled[first, stop] = _sampled_lap(
                self.measured.rows(first, stop), until, self.step_cadence, self.threshold
            )
        return self.sampled[first, stop]

    def lap_distance(self, first: int, stop: int) -> float | None:
        """Return the distance the samples of a window cover, scaled as automatic laps scale it.

        Args:
            first: The index of the window's first sample.
            stop: The index where the window ends.

        Returns:
            The distance in metres; ``None`` for a window that holds no sample.
        """
        if stop <= first:
            return None
        if self.distances is None:
            self.distances = _scaled_step_distances(self.session, self.streams, self.distance, self.threshold)
        return sum(self.distances[first:stop])


def _scaled_step_distances(
    session: activity_file_import_recording.Session, streams: _Streams, distance: float, threshold: float
) -> list[float]:
    """Return the distance each sample adds, scaled to end at the session's distance.

    Args:
        session: The session.
        streams: The session's streams.
        distance: The session's distance in metres.
        threshold: The session's pause threshold in seconds.

    Returns:
        The distance each sample adds in metres; unscaled when either the samples or the session cover no distance.
    """
    times = [time.timestamp() for time in session.samples.time]
    distances = _step_distances(session, streams, times, threshold)
    travelled = sum(distances)
    if travelled and distance:
        return [step * distance / travelled for step in distances]
    return distances


def _device_lap(
    lap: activity_file_import_recording.Lap,
    start: datetime,
    elapsed: float,
    source: _DeviceLapSource,
    last: bool,
    next_start: datetime | None,
) -> dict[str, object]:
    """Map a device lap to the row a stored lap has.

    Args:
        lap: The lap.
        start: The lap's start.
        elapsed: The lap's elapsed seconds.
        source: What the session's laps read their missing statistics from.
        last: Whether it is the session's last lap.
        next_start: The start of the next lap that starts later, ``None`` for the last one.

    Returns:
        The lap row; a statistic, a distance, an ascent or a descent the device left out is computed from the samples
        inside the lap as an automatic lap computes it, and cadence on foot is stored as steps per minute with the
        fractional columns cleared.
    """
    # A sample on the instant one lap ends and the next starts belongs to the later lap; the last lap keeps its end.
    # A lap never reaches past the next lap's start, so the laps' windows do not overlap and the samples are read once.
    end = start + timedelta(seconds=elapsed, microseconds=1 if last else 0)
    if next_start is not None:
        end = min(end, next_start)
    times = source.session.samples.time
    first, stop = bisect.bisect_left(times, start), bisect.bisect_left(times, end)
    sampled = source.lap_samples(first, stop)
    elevation = source.streams.elevation.over(first, stop)
    step_cadence = source.step_cadence
    avg_speed, max_speed = _lap_speed(lap)
    max_speed = max_speed or sampled.max_speed or None
    # A device's 0 power or cadence is a sensor that was not there, as at the session level: read from the samples.
    if step_cadence:
        avg_cadence = activities_computation.double_step_cadence(lap.avg_cadence or None, lap.avg_fractional_cadence)
        max_cadence = activities_computation.double_step_cadence(lap.max_cadence or None, lap.max_fractional_cadence)
        fractions: tuple[float | None, float | None] = (None, None)
    else:
        avg_cadence, max_cadence = lap.avg_cadence or None, lap.max_cadence or None
        fractions = (lap.avg_fractional_cadence, lap.max_fractional_cadence)
    return {
        "start_time": start,
        "start_position_lat": _first(lap.start_position_lat, sampled.start[0]),
        "start_position_long": _first(lap.start_position_long, sampled.start[1]),
        "end_position_lat": _first(lap.end_position_lat, sampled.end[0]),
        "end_position_long": _first(lap.end_position_long, sampled.end[1]),
        "total_elapsed_time": elapsed,
        "total_timer_time": lap.total_timer_time if lap.total_timer_time is not None else elapsed,
        "total_distance": _first(lap.total_distance, source.lap_distance(first, stop)),
        "total_cycles": lap.total_cycles,
        "total_calories": lap.total_calories,
        "avg_heart_rate": _first(lap.avg_heart_rate, sampled.avg_hr),
        "max_heart_rate": _first(lap.max_heart_rate, sampled.max_hr),
        "avg_cadence": _first(avg_cadence, sampled.avg_cad),
        "max_cadence": _first(max_cadence, sampled.max_cad),
        "avg_power": _first(lap.avg_power or None, sampled.avg_power),
        "max_power": _first(lap.max_power or None, sampled.max_power),
        # A flat lap has a genuine 0 m ascent and descent, distinct from missing data.
        "total_ascent": _first(lap.total_ascent, None if elevation is None else round(elevation[0])),
        "total_descent": _first(lap.total_descent, None if elevation is None else round(elevation[1])),
        "intensity": lap.intensity,
        "lap_trigger": lap.lap_trigger,
        "sport": lap.sport,
        "sub_sport": lap.sub_sport,
        "normalized_power": _first(lap.normalized_power or None, sampled.normalized_power),
        "total_work": lap.total_work,
        "avg_vertical_oscillation": lap.avg_vertical_oscillation,
        "avg_stance_time": lap.avg_stance_time,
        "avg_fractional_cadence": fractions[0],
        "max_fractional_cadence": fractions[1],
        "enhanced_avg_speed": avg_speed,
        "enhanced_max_speed": max_speed,
        "enhanced_avg_pace": _pace_of(avg_speed),
        "enhanced_max_pace": _pace_of(max_speed),
        "enhanced_min_altitude": lap.min_altitude,
        "enhanced_max_altitude": lap.max_altitude,
        "avg_vertical_ratio": lap.avg_vertical_ratio,
        "avg_step_length": lap.avg_step_length,
    }


def _step_distances(
    session: activity_file_import_recording.Session, streams: _Streams, times: Sequence[float], threshold: float
) -> list[float]:
    """Return the distance in metres each sample adds, from the source the activity's distance is read from.

    Args:
        session: The session.
        streams: The session's streams.
        times: The samples' times in seconds.
        threshold: The session's pause threshold in seconds.

    Returns:
        The increments of the device's distance samples when the session has any, the first sample adding none, else
        the geodesic length of each moving step.
    """
    samples = session.samples
    if any(value for value in samples.distance):
        previous: float | None = None
        increments: list[float] = []
        for value in samples.distance:
            if value is None:
                increments.append(0.0)
                continue
            # The first sample adds nothing: a counter that runs on from an earlier activity has covered that already.
            increments.append(0.0 if previous is None else max(value - previous, 0.0))
            previous = value
        return increments
    return activities_computation.moving_step_distances(
        times,
        samples.lat,
        samples.lon,
        streams.step_length,
        streams.sample_speed,
        threshold,
        _breaks(session),
        min_speed=_moving_speed_minimum(session),
    )


def _auto_laps(
    session: activity_file_import_recording.Session,
    streams: _Streams,
    distance: float,
    step_cadence: bool,
    lap_distance_km: float,
    threshold: float,
) -> list[Mapping[str, object]]:
    """Build laps of ``lap_distance_km`` over a session's whole distance, with no restart at a pause.

    The cumulative distance is the one the activity has: the device's distance samples, else the geodesic length of the
    moving steps, scaled to end at the activity's distance when that comes from the device's total. The laps add up to
    it and GPS jitter at a stop makes none. A lap closes at the first sample where the distance reaches the next
    multiple of the lap distance; the step ending there belongs wholly to the lap it closes. The first lap starts at
    the first sample and each later one at the closing sample of the one before, and a lap holds the samples after its
    start up to its closing sample, so every sample, step and second of moving time falls in exactly one lap. The
    last lap holds what remains.

    Args:
        session: The session.
        streams: The session's streams.
        distance: The session's distance in metres.
        step_cadence: Whether the activity is on foot, its cadence stored as steps per minute.
        lap_distance_km: The distance of a lap.
        threshold: The session's pause threshold in seconds.

    Returns:
        The lap rows in time order; none when the session has no distance to cut.

    Raises:
        InvalidInputError: When the distance would make more laps than a file may hold.
    """
    samples = session.samples
    times = [time.timestamp() for time in samples.time]
    distances = _scaled_step_distances(session, streams, distance, threshold)
    closes = activities_computation.lap_closes(distances, lap_distance_km * 1000)
    if not closes:
        return []
    if len(closes) > activity_file_import_recording.MAX_LAPS_PER_FILE:
        raise core_exceptions.InvalidInputError(
            f"The file would be cut into more than {activity_file_import_recording.MAX_LAPS_PER_FILE} laps"
        )
    timers = activities_computation.moving_durations(
        times, streams.sample_speed, threshold, min_speed=_moving_speed_minimum(session)
    )
    measured = dataclasses.replace(samples, speed=tuple(streams.peak_speed))
    laps: list[Mapping[str, object]] = []
    start = samples.time[0]
    first = 0
    start_position: tuple[float | None, float | None] | None = None
    for close in closes:
        end = samples.time[close]
        window = measured.rows(first, close + 1)
        until = samples.time[close + 1] if close + 1 < len(samples) else None
        sampled = _sampled_lap(window, until, step_cadence, threshold)
        distance = sum(distances[first : close + 1])
        timer = sum(timers[first : close + 1])
        avg_speed = distance / timer if timer else None
        elevation = streams.elevation.over(first, close + 1)
        start_position = start_position or sampled.start
        laps.append(
            {
                "start_time": core_timezone.to_utc_second(start),
                "start_position_lat": start_position[0],
                "start_position_long": start_position[1],
                "end_position_lat": sampled.end[0],
                "end_position_long": sampled.end[1],
                "total_elapsed_time": (end - start).total_seconds(),
                "total_timer_time": timer,
                "total_distance": distance,
                "avg_heart_rate": sampled.avg_hr,
                "max_heart_rate": sampled.max_hr,
                "avg_cadence": sampled.avg_cad,
                "max_cadence": sampled.max_cad,
                "avg_power": sampled.avg_power,
                "max_power": sampled.max_power,
                # A flat lap has a genuine 0 m ascent and descent, distinct from missing data.
                "total_ascent": None if elevation is None else round(elevation[0]),
                "total_descent": None if elevation is None else round(elevation[1]),
                "normalized_power": sampled.normalized_power,
                "enhanced_avg_pace": _pace_of(avg_speed),
                "enhanced_avg_speed": avg_speed,
                "enhanced_max_pace": _pace_of(sampled.max_speed),
                "enhanced_max_speed": sampled.max_speed,
            }
        )
        start = end
        first = close + 1
        start_position = sampled.end if sampled.end != (None, None) else None
    return laps


def _laps(
    session: activity_file_import_recording.Session,
    streams: _Streams,
    distance: float,
    step_cadence: bool,
    lap_distance_km: float,
    threshold: float,
) -> list[Mapping[str, object]]:
    """Build a session's laps: the device's when it recorded any, else one per ``lap_distance_km`` of moving distance.

    Args:
        session: The session.
        streams: The session's streams.
        distance: The session's distance in metres, which generated laps add up to.
        step_cadence: Whether the activity is on foot, its cadence stored as steps per minute.
        lap_distance_km: Distance after which a generated lap closes.
        threshold: The session's pause threshold in seconds, for averaging a device lap's samples.

    Returns:
        The lap rows in time order.
    """
    if session.laps:
        starts = sorted({lap.start_time for lap in session.laps})
        source = _DeviceLapSource(
            session=session,
            streams=streams,
            measured=dataclasses.replace(session.samples, speed=tuple(streams.peak_speed)),
            distance=distance,
            step_cadence=step_cadence,
            threshold=threshold,
        )
        return [
            _device_lap(
                lap,
                *_lap_window(session, i),
                source,
                i == len(session.laps) - 1,
                starts[later] if (later := bisect.bisect_right(starts, lap.start_time)) < len(starts) else None,
            )
            for i, lap in enumerate(session.laps)
        ]
    return _auto_laps(session, streams, distance, step_cadence, lap_distance_km, threshold)


def _swim_lengths(
    session: activity_file_import_recording.Session,
) -> list[activity_lengths_contracts.ActivityLengthsCreate]:
    """Build the pool lengths a lap swimmer swam, rests left out, each with the device lap it is in.

    Args:
        session: The session.

    Returns:
        The lengths in the order they were swum; empty for any other sport and when the file records none.
    """
    if session.sport != _LAP_SWIMMING:
        return []
    lap_starts = [lap.start_time for lap in session.laps]
    return [
        activity_lengths_contracts.ActivityLengthsCreate(
            number=number,
            # A length that starts before the first lap is in none.
            lap_number=(bisect.bisect_right(lap_starts, length.start_time) or None) if length.start_time else None,
            duration=length.total_timer_time,
            strokes=length.total_strokes,
            swim_stroke=_SWIM_STROKES.get(length.swim_stroke or ""),
        )
        for number, length in enumerate((item for item in session.lengths if item.length_type == _SWUM), start=1)
    ]


def _swim_stroke(
    lengths: Sequence[activity_lengths_contracts.ActivityLengthsCreate],
) -> activity_constants.SwimStroke | None:
    """Name the stroke of a swim from its lengths, as not every device names it for the session.

    Args:
        lengths: The lengths swum.

    Returns:
        The stroke of the lengths that name one, ``MIXED`` when they name several, ``None`` when none does.
    """
    strokes = {length.swim_stroke for length in lengths if length.swim_stroke is not None}
    return activity_constants.SwimStroke.MIXED if len(strokes) > 1 else next(iter(strokes), None)


def _cut(text: str | None, length: int) -> str | None:
    """Cut a file's text to what an activity holds.

    Args:
        text: The text, or ``None``.
        length: The most characters to keep.

    Returns:
        The text's first ``length`` characters, ``None`` without a text.
    """
    return None if text is None else text[:length]


def _description(recording: activity_file_import_recording.Recording) -> str | None:
    """Clean a file's description as storage does, then fit it to what an activity holds.

    A generated description (a stats table, say) is mostly markup, so cutting it before cleaning would lose text
    that fits once cleaned.

    Args:
        recording: The recording, for its description.

    Returns:
        The cleaned description, ``None`` when the file gives none or nothing is left once cleaned.
    """
    return core_sanitization.sanitize_markdown(recording.description) or None


def _name(
    recording: activity_file_import_recording.Recording,
    activity_name: str | None,
    default: str = activity_constants.DEFAULT_ACTIVITY_NAME,
) -> str:
    """Pick the activity's name: the caller's, else the file's, else the default.

    Args:
        recording: The recording.
        activity_name: The name the caller gave, if any.
        default: The name when neither the caller nor the file gives one.

    Returns:
        The name.
    """
    if activity_name:
        return activity_name
    if recording.name and recording.name != activity_constants.DEFAULT_ACTIVITY_NAME:
        return recording.name[:_MAX_TEXT_LENGTH]
    return default


def _heart_rate_source(
    recording: activity_file_import_recording.Recording, average_hr: int | None
) -> activity_constants.HeartRateSource | None:
    """Return the heart-rate source of an activity of a recording.

    Args:
        recording: The recording the activity comes from.
        average_hr: The activity's average heart rate.

    Returns:
        The recording's source; ``None`` for an activity without a heart rate, whatever sensors the file names.
    """
    return None if average_hr is None else recording.heart_rate_source


def _assemble_session(
    recording: activity_file_import_recording.Recording,
    session: activity_file_import_recording.Session,
    user_id: uuid.UUID,
    activity_name: str | None,
    default_timezone: str,
    lap_distance_km: float,
    *,
    is_leg: bool,
) -> activity_contracts.ParsedActivity:
    """Assemble one session into a parsed activity.

    Args:
        recording: The recording the session belongs to.
        session: The session.
        user_id: ID of the user the activity belongs to.
        activity_name: The name the caller gave, if any.
        default_timezone: The owner's timezone, used when the file yields none.
        lap_distance_km: Distance after which a generated lap closes.
        is_leg: Whether the session is a leg of a multisport parent, which is named for its sport.

    Returns:
        The parsed activity, its components keyed ``samples``, ``laps``, ``lengths``, ``sets``, ``climbs``
            and ``workout_steps``.
    """
    summary = session.summary
    streams = _build_streams(session)
    activity_type = (
        activity_constants.define_activity_type(session.sport)
        if session.sport
        else activity_constants.ActivityType.WORKOUT.stored
    )
    # Only the parent over legs is a multisport activity; one session called that has no legs to sum.
    if activity_type == activity_constants.ActivityType.MULTISPORT.stored:
        activity_type = activity_constants.ActivityType.WORKOUT.stored
    step_cadence = activity_constants.is_step_cadence_type(activity_type)

    elapsed = _elapsed(session)
    threshold = activities_computation.pause_threshold_seconds(list(session.samples.time))
    timer = _timer_time(session, streams, elapsed, threshold)
    distance = _distance(session, streams, timer, threshold, laps_first=recording.format == "tcx")
    active_time = _active_time(session, distance, timer)
    pace = _pace(activities_computation.calculate_pace_from_duration(distance, active_time))
    avg_speed, max_speed = _speeds(session, streams, distance, pace, threshold)
    avg_hr, max_hr = _heart_rate(session, threshold)
    avg_power, max_power, normalized_power = _power(session, threshold)
    avg_cadence, max_cadence = _cadence(session, step_cadence, threshold)
    elevation_gain, elevation_loss = _elevation(session, streams)

    laps = _laps(session, streams, distance, step_cadence, lap_distance_km, threshold)
    lengths = _swim_lengths(session)
    start = core_timezone.to_utc_second(session.start_time)

    stored_type = activity_constants.ActivityType.from_stored(activity_type)
    activity = activity_contracts.ActivityCore(
        user_id=user_id,
        name=stored_type.label if is_leg else _name(recording, activity_name),
        description=_description(recording),
        distance=round(distance) if distance else 0,
        activity_type=stored_type,
        start_time=start,
        end_time=core_timezone.to_utc_second(session.start_time + timedelta(seconds=elapsed)),
        timezone=_timezone(recording, session, activity_type, streams, default_timezone),
        total_elapsed_time=elapsed,
        total_timer_time=active_time,
        elevation_gain=elevation_gain,
        elevation_loss=elevation_loss,
        pace=pace,
        average_speed=avg_speed,
        max_speed=max_speed,
        average_power=avg_power,
        max_power=max_power,
        normalized_power=normalized_power,
        average_hr=avg_hr,
        max_hr=max_hr,
        average_cad=avg_cadence,
        max_cad=max_cadence,
        workout_feeling=summary.workout_feeling,
        workout_rpe=summary.workout_rpe,
        calories=summary.calories,
        tracker_manufacturer=_cut(recording.manufacturer, _MAX_TEXT_LENGTH),
        tracker_model=_cut(recording.product, _MAX_TEXT_LENGTH),
        heart_rate_source=_heart_rate_source(recording, avg_hr),
        total_cycles=summary.total_cycles,
        pool_length=summary.pool_length,
        pool_length_unit=_POOL_LENGTH_UNITS.get(summary.pool_length_unit or ""),
        # The active time is the lengths' own only when each has one, and it is what the count divides.
        length_count=len(lengths) if lengths and all(length.duration for length in lengths) else None,
        swim_stroke=_swim_stroke(lengths),
        start_latitude=streams.start_position[0] if streams.start_position else None,
        start_longitude=streams.start_position[1] if streams.start_position else None,
    )
    return activity_contracts.ParsedActivity(
        activity=activity,
        components={
            "samples": _build_samples(
                session, streams, start, step_cadence=step_cadence, distance=distance, threshold=threshold
            ),
            "laps": laps,
            "lengths": lengths or None,
            "sets": list(session.sets) if session.sets else None,
            "climbs": list(session.climbs) if session.climbs else None,
            "workout_steps": list(session.workout_steps) if session.workout_steps else None,
        },
    )


def _sum_or_none(values: Iterable[int | None]) -> int | None:
    """Add up the values a total is made of.

    Args:
        values: The legs' values, ``None`` for a leg that has none.

    Returns:
        The sum of the values that exist; ``None`` when none does.
    """
    present = [value for value in values if value is not None]
    return sum(present) if present else None


def _max_or_none(values: Iterable[int | None]) -> int | None:
    """Return the largest value that exists.

    Args:
        values: The legs' values, ``None`` for a leg that has none.

    Returns:
        The largest value; ``None`` when none exists.
    """
    present = [value for value in values if value is not None]
    return max(present) if present else None


def _timer_weighted_average(legs: Sequence[activity_contracts.ActivityCore], field: str) -> int | None:
    """Average a leg field over the legs that have it, each weighted by its timer time.

    Args:
        legs: The legs' activities.
        field: The name of the field to average.

    Returns:
        The rounded average; ``None`` when no leg has the field.
    """
    pairs = [(getattr(leg, field), leg.total_timer_time or 0.0) for leg in legs if getattr(leg, field) is not None]
    if not pairs:
        return None
    weight = sum(timer for _, timer in pairs)
    if weight <= 0:
        return round(sum(value for value, _ in pairs) / len(pairs))
    return round(sum(value * timer for value, timer in pairs) / weight)


def _assemble_parent(
    recording: activity_file_import_recording.Recording,
    legs: Sequence[activity_contracts.ParsedActivity],
    user_id: uuid.UUID,
    activity_name: str | None,
) -> activity_contracts.ParsedActivity:
    """Assemble the multisport activity over a recording's legs.

    Args:
        recording: The recording.
        legs: The assembled legs, in time order.
        user_id: ID of the user the activity belongs to.
        activity_name: The name the caller gave, if any.

    Returns:
        The parent activity: the legs' totals and no samples, laps, lengths, sets or workout steps.
    """
    activities = [leg.activity for leg in legs]
    first, last = activities[0], activities[-1]
    start_point = next((leg for leg in activities if leg.start_latitude is not None), first)
    start = first.start_time
    end = last.end_time
    timer = (
        recording.timer_time
        if recording.timer_time is not None
        else sum(leg.total_timer_time or 0.0 for leg in activities)
    )
    # A FIT session starts on a whole second, so back-to-back legs overlap by a fraction of one and their span can
    # fall short of the timer; the elapsed time is never less than the time the device timed.
    elapsed = max((end - start).total_seconds(), timer)
    average_hr = _timer_weighted_average(activities, "average_hr")
    activity = activity_contracts.ActivityCore(
        user_id=user_id,
        name=_name(recording, activity_name, _MULTISPORT_NAME),
        description=_description(recording),
        distance=sum(leg.distance for leg in activities),
        activity_type=activity_constants.ActivityType.MULTISPORT,
        start_time=start,
        end_time=end,
        timezone=first.timezone,
        total_elapsed_time=elapsed,
        total_timer_time=timer,
        elevation_gain=_sum_or_none(leg.elevation_gain for leg in activities),
        elevation_loss=_sum_or_none(leg.elevation_loss for leg in activities),
        average_power=_timer_weighted_average(activities, "average_power"),
        max_power=_max_or_none(leg.max_power for leg in activities),
        average_hr=average_hr,
        max_hr=_max_or_none(leg.max_hr for leg in activities),
        calories=_sum_or_none(leg.calories for leg in activities),
        tracker_manufacturer=_cut(recording.manufacturer, _MAX_TEXT_LENGTH),
        tracker_model=_cut(recording.product, _MAX_TEXT_LENGTH),
        heart_rate_source=_heart_rate_source(recording, average_hr),
        start_latitude=start_point.start_latitude,
        start_longitude=start_point.start_longitude,
    )
    return activity_contracts.ParsedActivity(
        activity=activity,
        components={
            "samples": None,
            "laps": [],
            "lengths": None,
            "sets": None,
            "climbs": None,
            "workout_steps": None,
        },
    )


def _own_distances(
    sessions: Sequence[activity_file_import_recording.Session],
) -> list[activity_file_import_recording.Session]:
    """Make each session's distance samples count from its own start.

    A device's distance counter often runs on through the sessions of one file, so a later session's records start at
    what the earlier ones covered. When a session's first distance is not below the last distance of the sessions
    before it, that distance is taken off its samples; a counter that restarts is left as it is.

    Args:
        sessions: The file's cleaned sessions in file order.

    Returns:
        The sessions, those with a continuing counter with the earlier distance subtracted.
    """
    rebased: list[activity_file_import_recording.Session] = []
    carried = 0.0
    for session in sessions:
        recorded = [value for value in session.samples.distance if value is not None]
        if not recorded:
            rebased.append(session)
            continue
        origin = carried if recorded[0] >= carried else 0.0
        carried = recorded[-1]
        if origin:
            samples = dataclasses.replace(
                session.samples,
                distance=tuple(None if value is None else value - origin for value in session.samples.distance),
            )
            session = dataclasses.replace(session, samples=samples)
        rebased.append(session)
    return rebased


def _advanced_distances(
    session: activity_file_import_recording.Session,
) -> activity_file_import_recording.Session:
    """Make a TCX session's distance samples count what the trackpoint counter advanced, when no lap gives a total.

    A TCX counter may start where an earlier activity ended or restart with a lap. A session with lap totals keeps its
    samples, as its distance is read from the laps.

    Args:
        session: The cleaned session.

    Returns:
        The session, its distance counting from 0; a value below half the one before it is a restart, a smaller step
        back adds nothing.
    """
    if any(lap.total_distance for lap in session.laps):
        return session
    travelled = 0.0
    previous: float | None = None
    distances: list[float | None] = []
    for value in session.samples.distance:
        if value is None:
            distances.append(None)
            continue
        if previous is None:
            previous = value
        elif value >= previous:
            travelled += value - previous
            previous = value
        elif value < previous / 2:
            travelled += value
            previous = value
        distances.append(travelled)
    return dataclasses.replace(session, samples=dataclasses.replace(session.samples, distance=tuple(distances)))


def _comparable_distances(
    file_format: activity_file_import_recording.FileFormat,
    sessions: Sequence[activity_file_import_recording.Session],
) -> list[activity_file_import_recording.Session]:
    """Make every session's distance samples count from the session's own start, as its format's counter requires.

    Args:
        file_format: The file's format.
        sessions: The file's cleaned sessions in file order.

    Returns:
        The sessions with their distance samples rebased.
    """
    if file_format == "tcx":
        return [_advanced_distances(session) for session in sessions]
    return _own_distances(sessions)


def assemble(
    recording: activity_file_import_recording.Recording,
    user_id: uuid.UUID,
    activity_name: str | None,
    default_timezone: str,
    lap_distance_km: float,
) -> activity_contracts.ParsedFile:
    """Assemble the activities of a recording, one per session, under a parent when it is multisport.

    Each session is cleaned first, see ``cleaning``. Privacy defaults, gear and provider ids are attached later by
    the ``activity_ingestion`` enrichment seam.

    Args:
        recording: The decoded file.
        user_id: ID of the user the activities belong to.
        activity_name: The name the caller gave; the file's name, or the default, when ``None``.
        default_timezone: The owner's IANA timezone, used only when the file yields none of its own.
        lap_distance_km: Distance after which a generated lap closes, for a session with no device laps.

    Returns:
        The activities of the sessions in time order, and the multisport parent when the recording is multisport with
        at least two sessions.
    """
    grouped = recording.multisport and len(recording.sessions) >= _MIN_LEGS
    activities = [
        _assemble_session(
            recording,
            session,
            user_id,
            activity_name,
            default_timezone,
            lap_distance_km,
            is_leg=grouped,
        )
        for session in _comparable_distances(
            recording.format, [activity_file_import_cleaning.clean_session(session) for session in recording.sessions]
        )
    ]
    parent = _assemble_parent(recording, activities, user_id, activity_name) if grouped else None
    return activity_contracts.ParsedFile(activities=activities, parent=parent)
