"""Threshold estimates from formulas, for an athlete who recorded none."""

from datetime import date

#: The constant of the ``220 - age`` max heart rate estimate.
_MAX_HEART_RATE_INTERCEPT = 220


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
