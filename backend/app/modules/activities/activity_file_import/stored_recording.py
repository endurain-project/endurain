"""Build the :class:`~modules.activities.activity_file_import.recording.Recording` of a stored activity.

The encoders write a recording, so a stored activity is turned into one to be written out: each stored session (the
activity, or each leg of a multisport one) becomes a session with its samples, laps and totals, under the activity's
name and description. The values are the stored ones: elevation is the smoothed series and a sample the cleaning
dropped stays dropped. A stored activity keeps no pauses, so a stretch the device was not timing stays a gap between
two samples. The cadence of an activity on foot is stored in steps per minute and a recording holds one leg's rate, so
it is halved.
"""

import math
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_file_import.contracts as activity_file_import_contracts
import modules.activities.activity_file_import.recording as activity_file_import_recording
import modules.activities.activity_laps.schema as activity_laps_schema
import modules.activities.activity_streams.contracts as activity_streams_contracts


def _utc(moment: datetime | None) -> datetime:
    """Return a stored start as a timezone-aware UTC time.

    Args:
        moment: The start; a naive one is UTC.

    Returns:
        The start in UTC.

    Raises:
        ValueError: When there is no start, which only a masked read lacks.
    """
    if moment is None:
        raise ValueError("A stored activity and its laps always have a start; a masked read cannot be written")
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _cadence(value: int | None, fraction: float | None, step_cadence: bool) -> tuple[int | None, float | None]:
    """Return a stored cadence statistic as a recording holds it: its whole part and its fraction.

    Args:
        value: The stored cadence; steps per minute on foot.
        fraction: Its stored fractional part.
        step_cadence: Whether the activity is on foot, its cadence halved to one leg's rate.

    Returns:
        The whole part and the fraction.
    """
    if value is None or not step_cadence:
        return value, fraction
    half = value / 2
    whole = math.floor(half)
    return whole, half - whole


def _samples(
    samples: activity_streams_contracts.ParsedSamples | None,
    start: datetime,
    step_cadence: bool,
    keep_distance: bool,
) -> activity_file_import_recording.Samples:
    """Return a stored activity's samples as a recording's sample table.

    Args:
        samples: The stored samples, ``None`` when there are none.
        start: The activity's start, UTC.
        step_cadence: Whether the activity is on foot, its cadence halved to one leg's rate.
        keep_distance: Whether to carry the distance the samples counted, which no encoder writes and an analysis reads
            before it measures the route.

    Returns:
        The table, one row per stored sample; a channel the activity does not have is ``None`` on every row.
    """
    if samples is None:
        return activity_file_import_recording.Samples()
    empty: tuple[None, ...] = (None,) * len(samples.offsets_ms)

    def column(values: Sequence[float | None] | None) -> tuple[float | None, ...]:
        return empty if values is None else tuple(values)

    def whole(values: Sequence[float | None] | None) -> tuple[int | None, ...]:
        return empty if values is None else tuple(None if value is None else round(value) for value in values)

    return activity_file_import_recording.Samples(
        time=tuple(start + timedelta(milliseconds=offset) for offset in samples.offsets_ms),
        lat=column(samples.latitude),
        lon=column(samples.longitude),
        altitude=column(samples.elevation),
        distance=column(samples.distance) if keep_distance else empty,
        speed=column(samples.speed),
        heart_rate=whole(samples.heart_rate),
        cadence=tuple(
            None if value is None else value / 2 if step_cadence else value for value in column(samples.cadence)
        ),
        power=whole(samples.power),
        temperature=column(samples.temperature),
    )


def _lap(lap: activity_laps_schema.ActivityLapsRead, step_cadence: bool) -> activity_file_import_recording.Lap:
    """Return a stored lap as a recording's lap.

    Args:
        lap: The stored lap.
        step_cadence: Whether the activity is on foot, its cadence halved to one leg's rate.

    Returns:
        The lap.
    """
    avg_cadence, avg_fraction = _cadence(lap.avg_cadence, lap.avg_fractional_cadence, step_cadence)
    max_cadence, max_fraction = _cadence(lap.max_cadence, lap.max_fractional_cadence, step_cadence)
    return activity_file_import_recording.Lap(
        start_time=_utc(lap.start_time),
        start_position_lat=lap.start_position_lat,
        start_position_long=lap.start_position_long,
        end_position_lat=lap.end_position_lat,
        end_position_long=lap.end_position_long,
        total_elapsed_time=lap.total_elapsed_time,
        total_timer_time=lap.total_timer_time,
        total_distance=lap.total_distance,
        total_cycles=lap.total_cycles,
        total_calories=lap.total_calories,
        avg_heart_rate=lap.avg_heart_rate,
        max_heart_rate=lap.max_heart_rate,
        avg_cadence=avg_cadence,
        max_cadence=max_cadence,
        avg_fractional_cadence=avg_fraction,
        max_fractional_cadence=max_fraction,
        avg_power=lap.avg_power,
        max_power=lap.max_power,
        normalized_power=lap.normalized_power,
        total_work=lap.total_work,
        total_ascent=lap.total_ascent,
        total_descent=lap.total_descent,
        avg_speed=lap.enhanced_avg_speed,
        max_speed=lap.enhanced_max_speed,
        min_altitude=lap.enhanced_min_altitude,
        max_altitude=lap.enhanced_max_altitude,
        intensity=lap.intensity,
        lap_trigger=lap.lap_trigger,
        sport=lap.sport,
        sub_sport=lap.sub_sport,
        avg_vertical_oscillation=lap.avg_vertical_oscillation,
        avg_stance_time=lap.avg_stance_time,
        avg_vertical_ratio=lap.avg_vertical_ratio,
        avg_step_length=lap.avg_step_length,
    )


def _summary(
    activity: activity_schema.ActivityRead, step_cadence: bool
) -> activity_file_import_recording.DeviceSummary:
    """Return a stored activity's totals as a recording's session summary.

    Args:
        activity: The stored activity.
        step_cadence: Whether the activity is on foot, its cadence halved to one leg's rate.

    Returns:
        The summary.
    """
    avg_cadence, avg_fraction = _cadence(activity.average_cad, None, step_cadence)
    max_cadence, max_fraction = _cadence(activity.max_cad, None, step_cadence)
    return activity_file_import_recording.DeviceSummary(
        total_elapsed_time=activity.total_elapsed_time,
        total_timer_time=activity.total_timer_time,
        distance=float(activity.distance),
        calories=activity.calories,
        avg_heart_rate=activity.average_hr,
        max_heart_rate=activity.max_hr,
        avg_cadence=avg_cadence,
        max_cadence=max_cadence,
        avg_fractional_cadence=avg_fraction,
        max_fractional_cadence=max_fraction,
        avg_power=activity.average_power,
        max_power=activity.max_power,
        normalized_power=activity.normalized_power,
        avg_speed=activity.average_speed,
        max_speed=activity.max_speed,
        total_ascent=activity.elevation_gain,
        total_descent=activity.elevation_loss,
        total_cycles=activity.total_cycles,
        workout_feeling=activity.workout_feeling,
        workout_rpe=activity.workout_rpe,
    )


def _session(
    stored: activity_file_import_contracts.StoredSession, keep_distance: bool
) -> activity_file_import_recording.Session:
    """Return one stored session as a recording's session.

    Args:
        stored: The stored activity, its samples and its laps.
        keep_distance: Whether the session carries the distance the samples counted.

    Returns:
        The session, named by the activity type's label, which ``define_activity_type`` reads back.
    """
    activity = stored.activity
    step_cadence = activity_constants.is_step_cadence_type(activity.activity_type.stored)
    start = _utc(activity.start_time)
    return activity_file_import_recording.Session(
        sport=activity.activity_type.label,
        start_time=start,
        samples=_samples(stored.samples, start, step_cadence, keep_distance),
        laps=tuple(_lap(lap, step_cadence) for lap in stored.laps),
        summary=_summary(activity, step_cadence),
    )


def recording_from_stored(
    activity: activity_schema.ActivityRead,
    sessions: Sequence[activity_file_import_contracts.StoredSession],
    file_format: activity_file_import_recording.FileFormat,
    *,
    keep_distance: bool = False,
) -> activity_file_import_recording.Recording:
    """Build the recording of a stored activity.

    Args:
        activity: The activity, which names the file and describes it.
        sessions: Its sessions in time order: the activity itself, or each leg of a multisport one.
        file_format: The format the recording is written as.
        keep_distance: Whether each session carries the distance its samples counted, which an analysis reads and an
            encoder has no use for.

    Returns:
        The recording.

    Raises:
        ValueError: When an activity or a lap has no start, which only a masked read lacks.
    """
    return activity_file_import_recording.Recording(
        format=file_format,
        sessions=tuple(_session(stored, keep_distance) for stored in sessions),
        name=activity.name,
        description=activity.description,
    )
