"""Time-in-zone maths for activity streams.

Pure computation over one channel's samples and the edges between its zones: no session, no ORM, no other module.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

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

    Each value counts the time it holds (:func:`activities_computation.held_values`), dropouts left out. A value on an
    edge belongs to the zone above it.

    Args:
        offsets_ms: Each sample's time, in milliseconds from the activity start.
        values: Each sample's value in the channel's unit, ``None`` where it has none; aligned with ``offsets_ms``.
        edges: The edges between neighbouring zones, ascending, in the channel's unit.
        zero_counts: Whether a value of 0 is a measurement (power: coasting) and not a dropout (heart rate, speed).

    Returns:
        The time in each of the ``len(edges) + 1`` zones, or ``None`` when no zone holds any time (no value, a
        single instant).
    """
    kept_values, held = activities_computation.held_values(offsets_ms, values, zero_counts=zero_counts)
    total = float(held.sum())
    if total == 0.0:
        return None

    zone_of = np.searchsorted(edges, kept_values, side="right")
    zone_time = np.bincount(zone_of, weights=held, minlength=len(edges) + 1)
    return ZoneBreakdownTimes(
        time_seconds=tuple(round(float(seconds)) for seconds in zone_time),
        percent=tuple(round(float(seconds) / total * 100, 2) for seconds in zone_time),
    )
