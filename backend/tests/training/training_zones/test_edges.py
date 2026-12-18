"""Tests of the absolute zone edges."""

import pytest

import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_zones.constants as training_zones_constants
import modules.training.training_zones.edges as training_zones_edges

_Method = training_zones_constants.ZoneMethod
_Metric = training_thresholds_constants.ThresholdMetric


def test_percent_max_hr_is_a_share_of_the_max() -> None:
    assert training_zones_edges.absolute_edges(_Method.PERCENT_MAX_HR, (60, 70, 80, 90), {_Metric.MAX_HR: 190}) == (
        114.0,
        133.0,
        152.0,
        171.0,
    )


def test_percent_hrr_adds_a_share_of_the_reserve_to_the_resting_rate() -> None:
    anchors = {_Metric.MAX_HR: 190, _Metric.RESTING_HR: 50}
    # 50 + 140 * e / 100
    assert training_zones_edges.absolute_edges(_Method.PERCENT_HRR, (50, 75), anchors) == (120.0, 155.0)


@pytest.mark.parametrize("resting", [190, 200])
def test_percent_hrr_is_unknown_when_the_max_is_not_above_the_resting_rate(resting) -> None:
    anchors = {_Metric.MAX_HR: 190, _Metric.RESTING_HR: resting}
    assert training_zones_edges.absolute_edges(_Method.PERCENT_HRR, (60, 70), anchors) is None


def test_percent_threshold_hr_is_a_share_of_the_threshold() -> None:
    assert training_zones_edges.absolute_edges(
        _Method.PERCENT_THRESHOLD_HR, (85, 100), {_Metric.THRESHOLD_HR: 160}
    ) == (
        136.0,
        160.0,
    )


def test_percent_ftp_is_a_share_of_the_ftp() -> None:
    assert training_zones_edges.absolute_edges(_Method.PERCENT_FTP, (55, 75, 150), {_Metric.FTP: 200}) == (
        110.0,
        150.0,
        300.0,
    )


def test_percent_threshold_pace_is_a_share_of_the_pace_returned_as_speed() -> None:
    # 300 s/km at 200 % is 600 s/km, 1000 / 600 m/s; at 100 % it is 1000 / 300 m/s.
    edges = training_zones_edges.absolute_edges(
        _Method.PERCENT_THRESHOLD_PACE, (200, 100), {_Metric.THRESHOLD_PACE: 300}
    )
    assert edges == pytest.approx((1000 / 600, 1000 / 300))


def test_percent_css_is_a_share_of_the_pace_returned_as_speed() -> None:
    # 100 s/100 m at 120 % is 120 s/100 m, 100 / 120 m/s; at 100 % it is 1 m/s.
    edges = training_zones_edges.absolute_edges(_Method.PERCENT_CSS, (120, 100), {_Metric.CSS: 100})
    assert edges == pytest.approx((100 / 120, 1.0))


@pytest.mark.parametrize(
    ("method", "edges", "metric"),
    [
        (_Method.PERCENT_THRESHOLD_PACE, (129, 113, 105, 100, 96, 89), _Metric.THRESHOLD_PACE),
        (_Method.PERCENT_CSS, (110, 100, 95), _Metric.CSS),
    ],
)
def test_pace_edges_ascend_as_speed(method, edges, metric) -> None:
    result = training_zones_edges.absolute_edges(method, edges, {metric: 270})
    assert result is not None
    assert list(result) == sorted(result)
    assert len(set(result)) == len(edges)


@pytest.mark.parametrize(
    ("method", "edges", "anchors"),
    [
        (_Method.PERCENT_MAX_HR, (60, 70), {}),
        (_Method.PERCENT_MAX_HR, (60, 70), {_Metric.MAX_HR: None}),
        (_Method.PERCENT_HRR, (60, 70), {_Metric.MAX_HR: 190}),
        (_Method.PERCENT_HRR, (60, 70), {_Metric.RESTING_HR: 50}),
        (_Method.PERCENT_HRR, (60, 70), {_Metric.MAX_HR: 190, _Metric.RESTING_HR: None}),
        (_Method.PERCENT_THRESHOLD_HR, (90, 100), {_Metric.MAX_HR: 190}),
        (_Method.PERCENT_FTP, (56, 76), {_Metric.FTP: None}),
        (_Method.PERCENT_THRESHOLD_PACE, (110, 100), {_Metric.CSS: 100}),
        (_Method.PERCENT_CSS, (110, 100), {_Metric.CSS: None}),
    ],
)
def test_an_unknown_anchor_gives_no_edges(method, edges, anchors) -> None:
    assert training_zones_edges.absolute_edges(method, edges, anchors) is None


@pytest.mark.parametrize(
    "edge", training_zones_constants.DEFAULT_ZONES[training_zones_constants.ZoneKind.HEART_RATE][0].edges_percent
)
def test_a_whole_bpm_falls_in_the_same_zone_as_the_integer_ceiling_of_the_edge(edge) -> None:
    # Before zones were settable, the lowest whole bpm in the zone above an edge was the integer ceiling of
    # max * edge / 100, ``-(-max * edge // 100)``. A heart rate is in the upper zone when it is at or above it.
    for maximum in range(30, 251):
        absolute = training_zones_edges.absolute_edges(
            _Method.PERCENT_MAX_HR, (edge,), {_Metric.MAX_HR: float(maximum)}
        )
        assert absolute is not None
        floor = -(-maximum * edge // 100)
        for heart_rate in range(0, 260):
            assert (heart_rate >= absolute[0]) == (heart_rate >= floor), (maximum, edge, heart_rate)
