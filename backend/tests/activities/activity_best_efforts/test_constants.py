"""The record catalogue: stable ids, what each record reads, which activity types it counts and what it believes."""

import pytest

import modules.activities.activity.constants as activity_constants
import modules.activities.activity_best_efforts.constants as best_efforts_constants
from modules.activities.activity_streams.constants import EFFORT_DISTANCE_METERS, EFFORT_POWER_SECONDS

_SPECS = best_efforts_constants.RECORD_SPECS
_Sport = best_efforts_constants.RecordSport
_Kind = best_efforts_constants.RecordKind

_RUN_ROADS = {1, 2, 34}
_BIKE_ROADS = {4, 5, 6, 27, 29}

#: ``name: (id, sport, target, qualifying activity types, ceiling)``.
_CATALOGUE = {
    "run_400m": (1, "run", 400, _RUN_ROADS, 10.5),
    "run_1k": (2, "run", 1000, _RUN_ROADS, 8.4),
    "run_1mile": (3, "run", 1609.344, _RUN_ROADS, 8.0),
    "run_5k": (4, "run", 5000, _RUN_ROADS, 7.3),
    "run_10k": (5, "run", 10000, _RUN_ROADS, 7.0),
    "run_15k": (6, "run", 15000, _RUN_ROADS, 7.0),
    "run_10mile": (7, "run", 16093.44, _RUN_ROADS, 7.0),
    "run_half_marathon": (8, "run", 21097.5, _RUN_ROADS, 6.8),
    "run_30k": (9, "run", 30000, _RUN_ROADS, 6.8),
    "run_marathon": (10, "run", 42195, _RUN_ROADS, 6.5),
    "run_50k": (11, "run", 50000, _RUN_ROADS, 6.5),
    "run_longest": (12, "run", None, {1, 2, 3, 34, 40}, None),
    "bike_10k": (20, "bike", 10000, _BIKE_ROADS, 25),
    "bike_20k": (21, "bike", 20000, _BIKE_ROADS, 25),
    "bike_40k": (22, "bike", 40000, _BIKE_ROADS, 25),
    "bike_100k": (23, "bike", 100000, _BIKE_ROADS, 25),
    "bike_longest": (24, "bike", None, _BIKE_ROADS, None),
    "bike_most_elevation": (25, "bike", None, _BIKE_ROADS, None),
    "bike_power_5s": (26, "bike", 5, {4, 5, 6, 7, 27, 28, 29}, 2500),
    "bike_power_1min": (27, "bike", 60, {4, 5, 6, 7, 27, 28, 29}, 2500),
    "bike_power_5min": (28, "bike", 300, {4, 5, 6, 7, 27, 28, 29}, 2500),
    "bike_power_20min": (29, "bike", 1200, {4, 5, 6, 7, 27, 28, 29}, 2500),
    "bike_power_60min": (30, "bike", 3600, {4, 5, 6, 7, 27, 28, 29}, 2500),
    "swim_pool_longest": (40, "swim", None, {8}, None),
    "swim_open_water_longest": (41, "swim", None, {9}, None),
}


def test_the_catalogue_is_listed_in_id_order_with_its_ids():
    assert [(spec.record_type.value, spec.record_type.stored) for spec in _SPECS.values()] == [
        (name, expected[0]) for name, expected in _CATALOGUE.items()
    ]
    assert list(_SPECS) == list(best_efforts_constants.RecordType)


@pytest.mark.parametrize("name", _CATALOGUE)
def test_a_record_has_its_sport_target_types_and_ceiling(name):
    _, sport, target, types, ceiling = _CATALOGUE[name]
    spec = _SPECS[best_efforts_constants.RecordType(name)]

    assert (spec.sport, spec.target, spec.ceiling) == (_Sport(sport), target, ceiling)
    assert {activity_type.stored for activity_type in spec.qualifying_types} == types


def test_the_sports_are_those_of_the_stats():
    assert {sport.value for sport in _Sport} <= activity_constants.ACTIVITY_TYPES_BY_SPORT.keys()


@pytest.mark.parametrize("spec", _SPECS.values(), ids=lambda spec: spec.record_type.value)
def test_a_record_reads_the_effort_that_measures_its_target_or_the_activity(spec):
    match spec.kind:
        case _Kind.FASTEST_DISTANCE:
            assert EFFORT_DISTANCE_METERS[spec.effort] == spec.target
        case _Kind.BEST_POWER:
            assert EFFORT_POWER_SECONDS[spec.effort] == spec.target
        case _:
            assert (spec.effort, spec.target, spec.ceiling) == (None, None, None)


def test_every_stored_effort_kind_is_read_by_a_record():
    read = {spec.effort for spec in _SPECS.values() if spec.effort is not None}

    assert read == {*EFFORT_DISTANCE_METERS, *EFFORT_POWER_SECONDS}


def test_a_multisport_activity_and_an_e_bike_qualify_for_nothing():
    types = {activity_type for spec in _SPECS.values() for activity_type in spec.qualifying_types}

    assert not types & {
        activity_constants.ActivityType.MULTISPORT,
        activity_constants.ActivityType.EBIKE_RIDE,
        activity_constants.ActivityType.EBIKE_MOUNTAIN_RIDE,
    }


@pytest.mark.parametrize(
    ("name", "believable"),
    [("run_10k", 10000 / 7.0), ("bike_10k", 10000 / 25), ("bike_power_5s", 2500), ("run_longest", None)],
)
def test_the_best_believable_value_is_the_fewest_seconds_or_the_most_watts(name, believable):
    assert _SPECS[best_efforts_constants.RecordType(name)].believable_value == believable
