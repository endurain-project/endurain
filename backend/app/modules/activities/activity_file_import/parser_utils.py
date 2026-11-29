"""Shared math for assembling an imported activity: lap generation, distance, pauses and power."""

import bisect
import itertools
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import core.timezone as core_timezone
import modules.activities.computation as activities_computation

# ISO 8601 datetime format used throughout the import pipeline
_DT_FMT = "%Y-%m-%dT%H:%M:%S"

KM_PER_MILE = 1.609344
DEFAULT_LAP_DISTANCE_KM = 1.0


def _parse_utc(time_str: str) -> datetime:
    """Parse a parser-emitted timestamp as a UTC-aware datetime.

    Every parser writes timestamps through ``core_timezone.format_utc``, which
    emits a UTC wall clock with no offset. Attaching UTC here makes that
    convention explicit at the point of use, so comparisons and subtractions are
    aware-to-aware instead of relying on both sides happening to be naive.

    Args:
        time_str: Timestamp string in ``%Y-%m-%dT%H:%M:%S`` form.

    Returns:
        The parsed instant, as UTC-aware.
    """
    return datetime.strptime(time_str, _DT_FMT).replace(tzinfo=UTC)


class TimedStream:
    """A waypoint stream with its timestamps parsed once, for repeated time-window lookups.

    Attributes:
        waypoints: The stream's waypoint dicts, in their original order.
    """

    def __init__(self, waypoints: Sequence[Mapping[str, Any]]) -> None:
        """Parse every timestamp of the stream once.

        Args:
            waypoints: Waypoint dicts each containing a ``'time'`` key with an ISO 8601 string.
        """
        self.waypoints = waypoints
        self._times = [_parse_utc(wp["time"]) for wp in waypoints]
        self._ordered = all(a <= b for a, b in itertools.pairwise(self._times))

    def sum_between(self, start: datetime, end: datetime, keys: Sequence[str]) -> tuple[float, ...] | None:
        """Sum the named values of the waypoints whose time falls in (start, end].

        The lower bound is exclusive, so a sample on the boundary between two laps belongs to the earlier lap only and
        laps that follow one another partition the stream. The bounds are cut to the whole second, as the waypoints'
        times are.

        Args:
            start: Exclusive lower bound, timezone-aware.
            end: Inclusive upper bound, timezone-aware.
            keys: The waypoint keys to sum.

        Returns:
            One sum per key; ``None`` when no sample falls in the window.
        """
        start_dt, end_dt = core_timezone.to_utc_second(start), core_timezone.to_utc_second(end)
        if self._ordered:
            indices: Iterable[int] = range(
                bisect.bisect_right(self._times, start_dt), bisect.bisect_right(self._times, end_dt)
            )
        else:
            indices = [i for i, time in enumerate(self._times) if start_dt < time <= end_dt]
        picked = [self.waypoints[i] for i in indices]
        if not picked:
            return None
        return tuple(sum(waypoint[key] for waypoint in picked) for key in keys)


def smooth_elevation_waypoints(ele_waypoints: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return an elevation stream with ``ele`` smoothed over time and the other keys unchanged.

    Args:
        ele_waypoints: Waypoints with an ISO 8601 ``time`` and a numeric ``ele`` in metres.

    Returns:
        New waypoints with the smoothed ``ele``; empty for an empty stream.
    """
    # The metric helpers live in this package's dependency-free computation module.

    times = [_parse_utc(waypoint["time"]).timestamp() for waypoint in ele_waypoints]
    smoothed = activities_computation.smooth_elevation(times, [waypoint["ele"] for waypoint in ele_waypoints])
    return [{**waypoint, "ele": ele} for waypoint, ele in zip(ele_waypoints, smoothed, strict=True)]


def elevation_step_waypoints(ele_waypoints: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return the smoothed elevation stream with the gain and loss counted at each sample.

    The hysteresis runs once over the whole activity, so any lap's gain is the sum of its samples' ``gain`` and the
    laps add up to the activity's gain (see ``sum_lap_elevation``).

    Args:
        ele_waypoints: Waypoints with an ISO 8601 ``time`` and a numeric ``ele`` in metres.

    Returns:
        The smoothed waypoints, each with ``gain`` and ``loss`` in metres; empty for an empty stream.
    """
    # The metric helpers live in this package's dependency-free computation module.

    smoothed = smooth_elevation_waypoints(ele_waypoints)
    gains, losses = activities_computation.elevation_steps([waypoint["ele"] for waypoint in smoothed])
    return [
        {**waypoint, "gain": gain, "loss": loss} for waypoint, gain, loss in zip(smoothed, gains, losses, strict=True)
    ]


def sum_lap_elevation(steps: TimedStream, start: datetime, end: datetime) -> tuple[float, float] | None:
    """Return a lap's gain and loss from the activity's per-sample counts.

    The lap holds the samples in (``start``, ``end``]: a sample on the boundary between two laps counts in the
    earlier one, so laps that follow one another add up to the activity's gain and loss.

    Args:
        steps: The stream from ``elevation_step_waypoints``, with its timestamps parsed once for every lap.
        start: The lap's start (exclusive), timezone-aware.
        end: The lap's end (inclusive), timezone-aware.

    Returns:
        The lap's (gain_m, loss_m); ``None`` when no sample falls within the lap.
    """
    sums = steps.sum_between(start, end, ("gain", "loss"))
    return None if sums is None else (sums[0], sums[1])


def resolve_timezone_from_lat_lon(
    latitude: float,
    longitude: float,
    fallback_tz: str,
) -> str:
    """Get timezone string via TimezoneFinder with a fallback.

    Args:
        latitude: WGS-84 latitude in decimal degrees.
        longitude: WGS-84 longitude in decimal degrees.
        fallback_tz: Timezone string to return when TimezoneFinder
            returns ``None``.

    Returns:
        IANA timezone string (e.g. ``'Europe/Lisbon'``).
    """
    return core_timezone.from_lat_lon(latitude, longitude, fallback_tz)
