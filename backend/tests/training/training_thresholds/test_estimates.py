"""Tests for the threshold estimates."""

from datetime import date

import pytest

import modules.training.training_thresholds.estimates as training_thresholds_estimates


def test_the_max_hr_estimate_uses_the_age_in_completed_years_the_day_before_the_birthday() -> None:
    assert training_thresholds_estimates.estimate_max_hr(date(1990, 6, 15), date(2024, 6, 14)) == 187


def test_the_max_hr_estimate_uses_the_new_age_on_the_birthday() -> None:
    assert training_thresholds_estimates.estimate_max_hr(date(1990, 6, 15), date(2024, 6, 15)) == 186


def test_a_leap_day_birthday_is_not_reached_on_the_last_day_of_february() -> None:
    assert training_thresholds_estimates.estimate_max_hr(date(2000, 2, 29), date(2023, 2, 28)) == 198


def test_a_leap_day_birthday_is_reached_on_the_first_of_march() -> None:
    assert training_thresholds_estimates.estimate_max_hr(date(2000, 2, 29), date(2023, 3, 1)) == 197


@pytest.mark.parametrize(
    ("value", "on_date", "expected"),
    [
        pytest.param(190, date(2015, 1, 1), 190.0, id="the same day"),
        pytest.param(190, date(2016, 1, 1), 189.3, id="a year"),
        pytest.param(190, date(2025, 1, 1), 183.0, id="ten years"),
        pytest.param(95, date(2025, 1, 1), 91.5, id="ten years of half the heart rate"),
        pytest.param(190, date(2014, 1, 1), 190.0, id="the year before"),
    ],
)
def test_a_heart_rate_loses_0_7_bpm_a_year_in_190(value: int, on_date: date, expected: float) -> None:
    aged = training_thresholds_estimates.aged_heart_rate(value, date(2015, 1, 1), on_date)

    assert aged == pytest.approx(expected, abs=0.01)
