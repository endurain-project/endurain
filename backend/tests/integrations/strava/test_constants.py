"""The Strava sport names the export writes, and the activity types they become."""

import pytest

import modules.activities.activity.constants as activity_constants
import modules.integrations.strava.constants as strava_constants

_TYPE = activity_constants.ActivityType


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Run", _TYPE.RUN),
        ("Ride", _TYPE.RIDE),
        ("Swim", _TYPE.LAP_SWIMMING),
        ("Virtual Ride", _TYPE.VIRTUAL_RIDE),
        ("Virtual Run", _TYPE.VIRTUAL_RUN),
        ("Trail Run", _TYPE.TRAIL_RUN),
        ("Mountain Bike Ride", _TYPE.MTB_RIDE),
        ("Gravel Ride", _TYPE.GRAVEL_RIDE),
        ("E-Bike Ride", _TYPE.EBIKE_RIDE),
        ("E-Mountain Bike Ride", _TYPE.EBIKE_MOUNTAIN_RIDE),
        ("Weight Training", _TYPE.STRENGTH_TRAINING),
        ("Crossfit", _TYPE.CROSSFIT),
        ("Workout", _TYPE.WORKOUT),
        ("Walk", _TYPE.WALK),
        ("Yoga", _TYPE.YOGA),
        ("Rowing", _TYPE.ROWING),
        ("Hike", _TYPE.HIKE),
        ("Rock Climb", _TYPE.ROCK_CLIMBING),
        ("Kitesurf", _TYPE.KITESURF),
        ("  mountain   bike ride ", _TYPE.MTB_RIDE),
        ("E-BIKE RIDE", _TYPE.EBIKE_RIDE),
    ],
)
def test_a_strava_sport_name_maps_to_its_activity_type(name, expected):
    assert strava_constants.activity_type_for_sport_name(name) is expected


@pytest.mark.parametrize("name", ["", "Underwater Basket Weaving", "Not A Sport"])
def test_an_unknown_sport_name_maps_to_nothing_rather_than_a_workout(name):
    assert strava_constants.activity_type_for_sport_name(name) is None
