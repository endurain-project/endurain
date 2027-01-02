"""Cut a decoded or stored session to a stretch of its recording.

A trim keeps the samples between two instants and everything the session holds that falls inside them. Every value is
then read from what is kept: a value the assembly would take from the session summary or from the lap the device wrote,
for a stretch those no longer cover, is left out so the assembly computes it from the kept samples. A figure for the
whole recording reported as the kept stretch's would be the worse error, and an activity left without calories reaches
the calorie estimator, which settles one for the stretch.

Pure: it reads a session and returns one, with no logging, no database and no provider.
"""

import bisect
import dataclasses
from datetime import datetime, timedelta

import modules.activities.activity_file_import.recording as activity_file_import_recording

#: The summary values a trim keeps, being the athlete's own rather than the recording's: nothing about the stretch
#: they describe changed, and no sample carries them. Every other summary value is left out, because the assembly
#: reads the summary before the samples and would otherwise store the whole recording's total as the stretch's.
_OWNED_BY_ATHLETE = ("workout_feeling", "workout_rpe")

#: A clamped lap's values the samples it no longer covers took part in, left out so
#: :func:`~modules.activities.activity_file_import.assembly._device_lap` reads them from the lap's kept samples: it
#: prefers what the device gave and falls back to the samples, so a value left out becomes one taken from what is kept.
#: The energy a lap cost, the work it did and the revolutions it counted are in on it too, though no sample channel
#: carries them and nothing computes them: the lap the window cuts ends without those three, since the whole lap's
#: figure is no figure for the stretch that is left.
#:
#: A lap's identity (its sport, trigger, intensity and workout step) and its elapsed time, which this shortens itself,
#: are not among them.
_FROM_KEPT_SAMPLES = (
    "total_cycles",
    "total_calories",
    "total_work",
    "start_position_lat",
    "start_position_long",
    "end_position_lat",
    "end_position_long",
    "total_timer_time",
    "total_distance",
    "avg_heart_rate",
    "max_heart_rate",
    "avg_cadence",
    "max_cadence",
    "avg_fractional_cadence",
    "max_fractional_cadence",
    "avg_power",
    "max_power",
    "normalized_power",
    "total_ascent",
    "total_descent",
    "avg_speed",
    "max_speed",
    "min_altitude",
    "max_altitude",
    "avg_vertical_oscillation",
    "avg_stance_time",
    "avg_vertical_ratio",
    "avg_step_length",
)


def _summary_of_kept_samples(
    summary: activity_file_import_recording.DeviceSummary,
) -> activity_file_import_recording.DeviceSummary:
    """Return a session summary leaving out every value a stretch of samples determines.

    Args:
        summary: The session's summary.

    Returns:
        The summary with those values left out, keeping only those in :data:`_OWNED_BY_ATHLETE`.
    """
    return dataclasses.replace(
        summary, **{field.name: None for field in dataclasses.fields(summary) if field.name not in _OWNED_BY_ATHLETE}
    )


def _distances_from_first_sample(
    samples: activity_file_import_recording.Samples,
) -> activity_file_import_recording.Samples:
    """Return a session's samples with its distance counted from its first sample.

    A distance channel counts on from where the stretch it describes began, so cutting a recording's head off would
    leave the kept samples counting from the trimmed-away stretch, and the assembly, which reads the last distance as
    the session's distance, would store the whole recording's. This is what
    :func:`~modules.activities.activity_file_import.assembly._own_distances` does to a later session of one file whose
    device's counter ran on from the session before it.

    Args:
        samples: The kept samples, whose distance starts wherever the whole recording's did.

    Returns:
        The samples with the first kept distance subtracted from every distance.
    """
    recorded = [value for value in samples.distance if value is not None]
    if not recorded or not recorded[0]:
        return samples
    origin = recorded[0]
    return dataclasses.replace(
        samples, distance=tuple(None if value is None else value - origin for value in samples.distance)
    )


def _clamped_lap(
    lap: activity_file_import_recording.Lap, start: datetime, end: datetime, reaches_session_end: bool
) -> activity_file_import_recording.Lap | None:
    """Return a lap inside a window, its values left out where the window cuts into it.

    Args:
        lap: The lap.
        start: The first instant the window keeps.
        end: The last instant the window keeps.
        reaches_session_end: Whether the window keeps the session's last sample, which decides whether a lap with no
            elapsed time, whose end the assembly reads as the session's end, is whole.

    Returns:
        The lap, its start pulled inside the window, its values left out unless the window leaves it whole; ``None``
        when the window starts after it ends.
    """
    first = max(lap.start_time, start)
    if first > end:
        return None
    lap_end = None if lap.total_elapsed_time is None else lap.start_time + timedelta(seconds=lap.total_elapsed_time)
    if lap_end is not None and lap_end < start:
        return None
    if first == lap.start_time and (reaches_session_end if lap_end is None else lap_end <= end):
        return lap
    return dataclasses.replace(
        lap,
        start_time=first,
        total_elapsed_time=None if lap_end is None else (min(lap_end, end) - first).total_seconds(),
        **{name: None for name in _FROM_KEPT_SAMPLES},
    )


def _pauses_in_window(
    pauses: tuple[activity_file_import_recording.Pause, ...], start: datetime, end: datetime
) -> tuple[activity_file_import_recording.Pause, ...]:
    """Return the pauses that overlap a window, each kept whole.

    A pause the window reaches at all still explains a stretch inside it the device was not timing, which is what the
    timer and the moving time are measured against; one wholly outside it explains nothing that is kept.

    Args:
        pauses: The session's pauses.
        start: The first instant the window keeps.
        end: The last instant the window keeps.

    Returns:
        The pauses overlapping the window, in the session's order.
    """
    return tuple(pause for pause in pauses if pause.start <= end and pause.end >= start)


def trim_session(
    session: activity_file_import_recording.Session,
    keep_from: datetime | None,
    keep_to: datetime | None,
) -> activity_file_import_recording.Session | None:
    """Return a session with only the recording between two instants.

    Args:
        session: The session.
        keep_from: The first instant to keep, ``None`` to keep from the session's start.
        keep_to: The last instant to keep, ``None`` to keep to its end. Inclusive: a sample at the bound is kept.

    Returns:
        The session with its samples, laps and pauses cut to the window, its start moved to the first kept sample and
        its distance counted from it, its summary left holding only what the samples cannot speak for, and its laps no
        longer taken as describing the session: the window may begin or end inside a lap, so the stretch's totals are
        read from its samples rather than from the laps. A window over every sample reads the whole recording the same
        way, which is what putting a trim right is: the values a trim wrote are those of the stretch it cut, not of the
        recording they are being undone from; ``None`` when the window keeps no sample.
    """
    times = session.samples.time
    if not times:
        return None
    first = 0 if keep_from is None else bisect.bisect_left(times, keep_from)
    last = len(times) if keep_to is None else bisect.bisect_right(times, keep_to)
    if first >= last:
        return None
    start, end = times[first], times[last - 1]
    return dataclasses.replace(
        session,
        samples=_distances_from_first_sample(session.samples.rows(first, last)),
        start_time=start,
        laps=tuple(
            clamped
            for lap in session.laps
            if (clamped := _clamped_lap(lap, start, end, last == len(times))) is not None
        ),
        pauses=_pauses_in_window(session.pauses, start, end),
        summary=_summary_of_kept_samples(session.summary),
        laps_add_up=False,
    )
