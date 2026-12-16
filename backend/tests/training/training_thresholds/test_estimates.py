"""Tests for the threshold estimates."""

from datetime import date

import modules.training.training_thresholds.estimates as training_thresholds_estimates


def test_the_max_hr_estimate_uses_the_age_in_completed_years_the_day_before_the_birthday() -> None:
    assert training_thresholds_estimates.estimate_max_hr(date(1990, 6, 15), date(2024, 6, 14)) == 187


def test_the_max_hr_estimate_uses_the_new_age_on_the_birthday() -> None:
    assert training_thresholds_estimates.estimate_max_hr(date(1990, 6, 15), date(2024, 6, 15)) == 186


def test_a_leap_day_birthday_is_not_reached_on_the_last_day_of_february() -> None:
    assert training_thresholds_estimates.estimate_max_hr(date(2000, 2, 29), date(2023, 2, 28)) == 198


def test_a_leap_day_birthday_is_reached_on_the_first_of_march() -> None:
    assert training_thresholds_estimates.estimate_max_hr(date(2000, 2, 29), date(2023, 3, 1)) == 197
