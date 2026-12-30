"""Estimate the calories of an activity that recorded none: pure arithmetic, no database and no other module.

The first method an activity has what it needs for wins:

1. Power, for a ride: the work in kJ at a cyclist's gross efficiency of 24%. It needs nothing of the owner.
2. Heart rate: Keytel et al. (2005), "Prediction of energy expenditure from heart rate monitoring during submaximal
   exercise", the equations without VO2max. They need the owner's weight, age and sex, male or female.
3. The type's metabolic equivalent (MET), after the Compendium of Physical Activities: MET * kg * hours. It needs the
   owner's weight.

Every method counts the active time, so a pause burns nothing.
"""

import bisect
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

import modules.activities.activity.constants as activity_constants

_TYPE = activity_constants.ActivityType

#: The share of the energy a cyclist spends that reaches the pedals.
GROSS_EFFICIENCY = 0.24

#: Kilojoules in a kilocalorie.
KJ_PER_KCAL = 4.184

#: The types whose power is a bike's, measured at the cranks or the hub: power estimates their calories.
_POWER_TYPES = frozenset(
    activity_type
    for activity_type in _TYPE
    if activity_type.stored in activity_constants.ACTIVITY_TYPES_BY_SPORT["bike"]
)

#: The metabolic equivalent of each activity type but multisport, whose calories are its legs'.
MET_BY_TYPE: dict[activity_constants.ActivityType, float] = {
    _TYPE.RUN: 9.8,
    _TYPE.TRAIL_RUN: 9.0,
    _TYPE.VIRTUAL_RUN: 9.8,
    _TYPE.TRACK_RUN: 9.8,
    _TYPE.TREADMILL_RUN: 9.0,
    _TYPE.RIDE: 7.5,
    _TYPE.GRAVEL_RIDE: 8.0,
    _TYPE.MTB_RIDE: 8.5,
    _TYPE.VIRTUAL_RIDE: 6.8,
    _TYPE.COMMUTING_RIDE: 6.8,
    _TYPE.INDOOR_RIDE: 6.8,
    _TYPE.MIXED_SURFACE_RIDE: 8.0,
    _TYPE.EBIKE_RIDE: 4.0,
    _TYPE.EBIKE_MOUNTAIN_RIDE: 5.0,
    _TYPE.LAP_SWIMMING: 7.0,
    _TYPE.OPEN_WATER_SWIMMING: 6.0,
    _TYPE.WORKOUT: 5.0,
    _TYPE.WALK: 3.5,
    _TYPE.INDOOR_WALK: 3.5,
    _TYPE.HIKE: 6.0,
    _TYPE.ROWING: 7.0,
    _TYPE.YOGA: 2.5,
    _TYPE.ALPINE_SKI: 5.3,
    _TYPE.NORDIC_SKI: 9.0,
    _TYPE.SNOWBOARD: 5.3,
    _TYPE.TRANSITION: 4.0,
    _TYPE.STRENGTH_TRAINING: 3.5,
    _TYPE.CROSSFIT: 8.0,
    _TYPE.TENNIS: 7.3,
    _TYPE.TABLE_TENNIS: 4.0,
    _TYPE.BADMINTON: 5.5,
    _TYPE.SQUASH: 7.3,
    _TYPE.RACQUETBALL: 7.0,
    _TYPE.PICKLEBALL: 4.5,
    _TYPE.WINDSURF: 5.0,
    _TYPE.STAND_UP_PADDLING: 6.0,
    _TYPE.SURF: 3.0,
    _TYPE.ICE_SKATE: 7.0,
    _TYPE.SOCCER: 7.0,
    _TYPE.PADEL: 6.0,
    _TYPE.CARDIO_TRAINING: 6.0,
    _TYPE.KAYAKING: 5.0,
    _TYPE.SAILING: 3.0,
    _TYPE.SNOW_SHOEING: 5.3,
    _TYPE.INLINE_SKATING: 7.5,
    _TYPE.HIIT: 8.0,
    _TYPE.JUMP_ROPE: 11.0,
    # The Compendium's low to moderate climbing: the active time of a session holds the rests between the climbs.
    _TYPE.ROCK_CLIMBING: 5.8,
    _TYPE.INDOOR_CLIMBING: 5.8,
    _TYPE.BOULDERING: 5.8,
    _TYPE.MOUNTAINEERING: 8.0,
    # The Compendium rates kitesurfing in a crossing trial only (11.0), so a session takes windsurfing's value.
    _TYPE.KITESURF: 5.0,
}


class Sex(StrEnum):
    """The sex Keytel's equations distinguish.

    Attributes:
        MALE: The equation fitted to men.
        FEMALE: The equation fitted to women.
    """

    MALE = "male"
    FEMALE = "female"


@dataclass(frozen=True)
class Body:
    """What an estimate knows of the owner on the activity's day.

    Attributes:
        weight_kg: The owner's weight, ``None`` when they recorded none.
        age: The owner's age in completed years, ``None`` without a birthdate.
        sex: The owner's sex, ``None`` when it is unspecified.
    """

    weight_kg: float | None
    age: int | None
    sex: Sex | None


@dataclass(frozen=True)
class Estimate:
    """An activity's estimated calories.

    Attributes:
        calories: The estimate in kilocalories.
        method: How it was estimated.
    """

    calories: int
    method: activity_constants.CaloriesMethod


def _from_power(average_power: int, active_seconds: float) -> float:
    """Return the kcal a rider spends producing the average power over the active time."""
    return average_power * active_seconds / 1000 / GROSS_EFFICIENCY / KJ_PER_KCAL


def _from_heart_rate(average_hr: int, weight_kg: float, age: int, sex: Sex, active_seconds: float) -> float:
    """Return the kcal Keytel's equation gives for the average heart rate over the active time."""
    if sex is Sex.MALE:
        kj_per_minute = -55.0969 + 0.6309 * average_hr + 0.1988 * weight_kg + 0.2017 * age
    else:
        kj_per_minute = -20.4022 + 0.4472 * average_hr - 0.1263 * weight_kg + 0.074 * age
    return kj_per_minute / KJ_PER_KCAL * active_seconds / 60


def estimate(
    *,
    activity_type: activity_constants.ActivityType,
    active_seconds: float | None,
    average_power: int | None,
    average_hr: int | None,
    body: Body,
) -> Estimate | None:
    """Estimate an activity's calories by the first method it has what it needs for.

    A heart rate too low for Keytel's equation, which then gives nothing or less, falls through to the MET estimate.

    Args:
        activity_type: The activity's type.
        active_seconds: Its active (timer) time.
        average_power: Its average power in watts, ``None`` when it recorded none.
        average_hr: Its average heart rate in bpm, ``None`` when it recorded none.
        body: The owner on the activity's day.

    Returns:
        The estimate, or ``None`` when no method applies: no active time, a multisport activity, or neither power for a
        ride nor the owner's weight.
    """
    if not active_seconds or activity_type is _TYPE.MULTISPORT:
        return None
    method = activity_constants.CaloriesMethod
    if average_power and activity_type in _POWER_TYPES:
        return Estimate(round(_from_power(average_power, active_seconds)), method.POWER)
    if body.weight_kg is None:
        return None
    if average_hr and body.age is not None and body.sex is not None:
        calories = round(_from_heart_rate(average_hr, body.weight_kg, body.age, body.sex, active_seconds))
        if calories > 0:
            return Estimate(calories, method.HEART_RATE)
    return Estimate(round(MET_BY_TYPE[activity_type] * body.weight_kg * active_seconds / 3600), method.MET)


def weight_on(weights: Sequence[tuple[date, float]], day: date) -> float | None:
    """Return the owner's weight on a day: the latest recorded on or before it, else the earliest after it.

    A weight recorded after the activity is the closest thing there is to the weight on its day, so an owner's first
    weight also estimates the activities stored before it.

    Args:
        weights: The owner's weights by date, oldest first.
        day: The activity's local date.

    Returns:
        The weight in kilograms, or ``None`` when the owner recorded none.
    """
    if not weights:
        return None
    index = bisect.bisect_right(weights, day, key=lambda weight: weight[0])
    return weights[index - 1][1] if index else weights[0][1]


def age_on(birthdate: date | None, day: date) -> int | None:
    """Return the owner's age in completed years on a day.

    Args:
        birthdate: The owner's birthdate, ``None`` when they gave none.
        day: The activity's local date.

    Returns:
        The age, or ``None`` without a birthdate or before it.
    """
    if birthdate is None or day < birthdate:
        return None
    return day.year - birthdate.year - ((day.month, day.day) < (birthdate.month, birthdate.day))
