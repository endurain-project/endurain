"""Threshold estimates from formulas: a max heart rate from the age, and what a measured heart rate is worth later."""

from datetime import date

#: The constant of the ``220 - age`` max heart rate estimate.
_MAX_HEART_RATE_INTERCEPT = 220

#: The share of a heart rate lost each year: 0.7 bpm for a max heart rate of 190. A chosen value.
_HEART_RATE_DECLINE_PER_YEAR = 0.7 / 190

_DAYS_PER_YEAR = 365.25


def estimate_max_hr(birthdate: date, on_date: date) -> int:
    """Estimate a max heart rate as ``220 - age``, the age taken on a given date.

    The age is in completed years: someone born in December is not a year older until their birthday, which
    comparing birth years alone would get wrong by a full year for eleven months.

    Args:
        birthdate: The athlete's date of birth.
        on_date: The date to take the age on, such as the day of an activity.

    Returns:
        The estimated max heart rate, in bpm.
    """
    had_birthday = (on_date.month, on_date.day) >= (birthdate.month, birthdate.day)
    age = on_date.year - birthdate.year - (0 if had_birthday else 1)
    return _MAX_HEART_RATE_INTERCEPT - age


def aged_heart_rate(value: int, measured_on: date, on_date: date) -> float:
    """Return what a heart rate measured on a day is worth on another, as it declines with age.

    Args:
        value: The heart rate measured, in bpm.
        measured_on: The day it was measured.
        on_date: The day to age it to; a day before the measurement leaves it unchanged.

    Returns:
        The unrounded heart rate, in bpm.
    """
    years = max((on_date - measured_on).days, 0) / _DAYS_PER_YEAR
    return value * (1 - _HEART_RATE_DECLINE_PER_YEAR * years)
