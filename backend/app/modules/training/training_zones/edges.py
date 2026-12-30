"""Absolute zone edges from percentages and the thresholds they are a percentage of."""

from collections.abc import Mapping

import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_zones.constants as training_zones_constants

_Metric = training_thresholds_constants.ThresholdMetric
_Method = training_zones_constants.ZoneMethod


def absolute_edges(
    method: training_zones_constants.ZoneMethod,
    edges_percent: tuple[int, ...] | list[int],
    anchors: Mapping[training_thresholds_constants.ThresholdMetric, float | None],
) -> tuple[float, ...] | None:
    """Turn percentage edges into bpm, watts or metres per second.

    The edges are in the channel's own unit and always ascend: a pace method's percentages descend, so their
    speeds ascend. Each product is taken before the division by 100, so a whole-bpm bound is exact.

    Args:
        method: How the edges are read.
        edges_percent: The edges, in whole percent of the method's anchor.
        anchors: The threshold values in force, by metric; a metric with no value is ``None`` or absent.

    Returns:
        The edges, ascending, or ``None`` when an anchor the method needs is unknown, or when the heart-rate reserve
        is not positive.
    """
    values = [anchors.get(metric) for metric in training_zones_constants.ANCHORS_BY_METHOD[method]]
    if any(value is None for value in values):
        return None
    if method is _Method.PERCENT_HRR:
        maximum, resting = values
        if maximum is None or resting is None or maximum <= resting:
            return None
        return tuple(resting + (maximum - resting) * edge / 100 for edge in edges_percent)
    anchor = values[0]
    if anchor is None:
        return None
    if method is _Method.PERCENT_THRESHOLD_PACE:
        # pace = anchor * edge / 100 s/km; speed = 1000 / pace m/s
        return tuple(100_000 / (anchor * edge) for edge in edges_percent)
    if method is _Method.PERCENT_CSS:
        # pace = anchor * edge / 100 s/100 m; speed = 100 / pace m/s
        return tuple(10_000 / (anchor * edge) for edge in edges_percent)
    return tuple(anchor * edge / 100 for edge in edges_percent)
