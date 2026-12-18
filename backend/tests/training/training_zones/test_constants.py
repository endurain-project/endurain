"""Tests that the training zones constants agree with each other and with the thresholds."""

import pytest

import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_zones.constants as training_zones_constants
import modules.training.training_zones.schema as training_zones_schema

_Kind = training_zones_constants.ZoneKind
_Method = training_zones_constants.ZoneMethod
_Metric = training_thresholds_constants.ThresholdMetric
_Sport = training_thresholds_constants.TrainingSport

# Methods whose allowed sports are exactly their anchor's. The others are the explicit exceptions below.
_PLAIN_ANCHOR = {
    _Method.PERCENT_MAX_HR: _Metric.MAX_HR,
    _Method.PERCENT_THRESHOLD_HR: _Metric.THRESHOLD_HR,
    _Method.PERCENT_THRESHOLD_PACE: _Metric.THRESHOLD_PACE,
    _Method.PERCENT_CSS: _Metric.CSS,
}


def test_every_method_states_its_sports_anchors_and_bounds() -> None:
    methods = set(_Method)
    assert set(training_zones_constants.ALLOWED_SPORTS_BY_METHOD) == methods
    assert set(training_zones_constants.ANCHORS_BY_METHOD) == methods
    assert set(training_zones_constants.EDGE_BOUNDS) == methods


@pytest.mark.parametrize(("method", "metric"), list(_PLAIN_ANCHOR.items()))
def test_a_methods_sports_are_its_anchors_sports(method, metric) -> None:
    assert (
        training_zones_constants.ALLOWED_SPORTS_BY_METHOD[method]
        == training_thresholds_constants.ALLOWED_SPORTS[metric]
    )


def test_percent_ftp_is_the_ftp_sports_and_all_sports() -> None:
    # An FTP is recorded per sport, never for all sports, but the percentages may apply to every sport.
    assert training_zones_constants.ALLOWED_SPORTS_BY_METHOD[_Method.PERCENT_FTP] == (
        training_thresholds_constants.ALLOWED_SPORTS[_Metric.FTP] | {None}
    )


def test_power_zones_are_for_cycling_running_and_all_sports_and_pace_zones_for_running_and_swimming() -> None:
    allowed = training_zones_constants.ALLOWED_SPORTS_BY_METHOD
    assert allowed[_Method.PERCENT_FTP] == {_Sport.BIKE, _Sport.RUN, None}
    assert allowed[_Method.PERCENT_THRESHOLD_PACE] == {_Sport.RUN}
    assert allowed[_Method.PERCENT_CSS] == {_Sport.SWIM}


def test_percent_hrr_is_the_max_hr_sports() -> None:
    # The resting heart rate is for all sports only, so the max heart rate's sports decide.
    assert (
        training_zones_constants.ALLOWED_SPORTS_BY_METHOD[_Method.PERCENT_HRR]
        == training_thresholds_constants.ALLOWED_SPORTS[_Metric.MAX_HR]
    )


def test_every_anchor_of_a_method_is_a_threshold_metric() -> None:
    for anchors in training_zones_constants.ANCHORS_BY_METHOD.values():
        assert anchors
        assert set(anchors) <= set(_Metric)


def test_every_method_belongs_to_exactly_one_kind() -> None:
    assert set(training_zones_constants.METHODS_BY_KIND) == set(_Kind)
    owners = [kind for kind, methods in training_zones_constants.METHODS_BY_KIND.items() for _ in methods]
    assert len(owners) == len(set(_Method))
    assert set().union(*training_zones_constants.METHODS_BY_KIND.values()) == set(_Method)


def test_the_descending_methods_are_the_pace_methods() -> None:
    assert training_zones_constants.METHODS_BY_KIND[_Kind.PACE] == training_zones_constants.DESCENDING_METHODS


def test_every_default_states_a_method_of_its_kind() -> None:
    assert set(training_zones_constants.DEFAULT_ZONES) == set(_Kind)
    for kind, defaults in training_zones_constants.DEFAULT_ZONES.items():
        assert defaults
        for default in defaults:
            assert default.method in training_zones_constants.METHODS_BY_KIND[kind]


@pytest.mark.parametrize("kind", list(_Kind))
def test_every_default_passes_the_zone_set_rules_for_every_sport_it_applies_to(kind) -> None:
    for default in training_zones_constants.DEFAULT_ZONES[kind]:
        assert default.sports
        assert default.sports <= training_zones_constants.ALLOWED_SPORTS_BY_METHOD[default.method]
        for sport in default.sports:
            training_zones_schema.check_zone_set(kind, sport, default.method, default.edges_percent)


@pytest.mark.parametrize("kind", list(_Kind))
def test_the_defaults_of_a_kind_never_share_a_sport(kind) -> None:
    sports = [sport for default in training_zones_constants.DEFAULT_ZONES[kind] for sport in default.sports]
    assert len(sports) == len(set(sports))


def test_the_default_heart_rate_zones_are_the_ones_before_zones_were_settable() -> None:
    (default,) = training_zones_constants.DEFAULT_ZONES[_Kind.HEART_RATE]
    assert (default.method, default.edges_percent) == (_Method.PERCENT_MAX_HR, (60, 70, 80, 90))
    assert default.sports == set(_Sport) | {None}


def test_the_default_power_zones_are_coggans_for_cycling_and_stryds_for_running() -> None:
    by_sports = {default.sports: default for default in training_zones_constants.DEFAULT_ZONES[_Kind.POWER]}
    assert set(by_sports) == {frozenset({_Sport.BIKE}), frozenset({_Sport.RUN})}
    coggan = by_sports[frozenset({_Sport.BIKE})]
    stryd = by_sports[frozenset({_Sport.RUN})]
    assert (coggan.method, coggan.edges_percent) == (_Method.PERCENT_FTP, (56, 76, 91, 106, 121, 151))
    assert (stryd.method, stryd.edges_percent) == (_Method.PERCENT_FTP, (80, 90, 100, 115))


def test_the_default_pace_zones_are_friels_for_running_only() -> None:
    (default,) = training_zones_constants.DEFAULT_ZONES[_Kind.PACE]
    assert (default.method, default.edges_percent) == (_Method.PERCENT_THRESHOLD_PACE, (129, 113, 105, 100, 96, 89))
    assert default.sports == {_Sport.RUN}


def test_the_edge_counts_make_three_to_ten_zones() -> None:
    assert (training_zones_constants.MIN_EDGES + 1, training_zones_constants.MAX_EDGES + 1) == (3, 10)
