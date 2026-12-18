"""Time-in-zone maths for activity streams.

Pure computation over one channel's samples and the edges between its zones: no session, no ORM, no other module.
"""

import datetime
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.computation as activities_computation


@dataclass(frozen=True, kw_only=True)
class ZoneBreakdownTimes:
    """The time an activity spent in each zone of one channel, from the lowest zone to the highest.

    Attributes:
        time_seconds: The time in each zone, in whole seconds.
        percent: The share of the counted time in each zone, 0-100 with two decimals.
    """

    time_seconds: tuple[int, ...]
    percent: tuple[float, ...]


def compute_zone_breakdown_sync(
    offsets_ms: Sequence[int],
    values: Sequence[float | None],
    edges: Sequence[float],
    *,
    zero_counts: bool,
) -> ZoneBreakdownTimes | None:
    """Compute the time spent in each zone of one channel of an activity's samples.

    Each sample holds its value until the next sample, capped at the pause threshold of the channel's own samples,
    so a smart recording that stores a value for ten seconds counts ten seconds, and a pause adds no more than the
    threshold. Samples sharing an instant share it. A sample without a value is another channel's: the value before
    it holds through it. A value below 0, or of 0 when zeros do not count, is a dropout: it is left out together with
    its time, so the value before it gains none of it. A value on an edge belongs to the zone above it.

    Args:
        offsets_ms: Each sample's time, in milliseconds from the activity start.
        values: Each sample's value in the channel's unit, ``None`` where it has none; aligned with ``offsets_ms``.
        edges: The edges between neighbouring zones, ascending, in the channel's unit.
        zero_counts: Whether a value of 0 is a measurement (power: coasting) and not a dropout (heart rate, speed).

    Returns:
        The time in each of the ``len(edges) + 1`` zones, or ``None`` when no zone holds any time (no value, a
        single instant).
    """
    measured = [(offset, value) for offset, value in zip(offsets_ms, values, strict=True) if value is not None]
    # The channel's own sampling sets the threshold, not the samples of the other channels in between.
    threshold = activities_computation.pause_threshold_seconds(
        [activity_streams_constants.SAMPLE_EPOCH + datetime.timedelta(milliseconds=offset) for offset, _ in measured]
    )
    # Held over every sample of the channel, dropouts included, so a dropout keeps its own time and is then left out.
    held_all = activities_computation.held_seconds([offset / 1000 for offset, _ in measured], threshold)
    kept = [
        (value, seconds)
        for (_, value), seconds in zip(measured, held_all, strict=True)
        if value > 0 or (zero_counts and value == 0)
    ]
    if not kept:
        return None
    held = np.array([seconds for _, seconds in kept])
    total = float(held.sum())
    if total == 0.0:
        return None

    zone_of = np.searchsorted(edges, np.array([float(value) for value, _ in kept]), side="right")
    zone_time = np.bincount(zone_of, weights=held, minlength=len(edges) + 1)
    return ZoneBreakdownTimes(
        time_seconds=tuple(round(float(seconds)) for seconds in zone_time),
        percent=tuple(round(float(seconds) / total * 100, 2) for seconds in zone_time),
    )
