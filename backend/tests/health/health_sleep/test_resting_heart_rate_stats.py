"""The resting heart rate summary of a date range, on the real database."""

from datetime import date

import pytest

import modules.health.health_sleep.crud as health_sleep_crud
import modules.health.health_sleep.integration_service as health_sleep_integration
from tests._factories.health import make_health_sleep
from tests._factories.users import make_user

_START = date(2025, 3, 1)
_END = date(2025, 3, 14)


@pytest.fixture
def user(db):
    return make_user(db)


@pytest.fixture
def other(db):
    return make_user(db)


def test_a_range_without_a_resting_heart_rate_has_no_stats(db, user):
    make_health_sleep(db, user.id, date=date(2025, 3, 5))

    assert health_sleep_crud.get_resting_heart_rate_stats(user.id, _START, _END, db) is None


def test_the_median_the_count_and_the_latest_night_are_reported(db, user):
    for day, rate in ((3, 50), (9, 70), (6, 51)):
        make_health_sleep(db, user.id, date=date(2025, 3, day), resting_heart_rate=rate)

    stats = health_sleep_crud.get_resting_heart_rate_stats(user.id, _START, _END, db)

    assert stats is not None
    assert (stats.median, stats.nights, stats.latest_date) == (51.0, 3, date(2025, 3, 9))


def test_an_even_number_of_nights_has_a_median_between_the_middle_two(db, user):
    make_health_sleep(db, user.id, date=date(2025, 3, 3), resting_heart_rate=50)
    make_health_sleep(db, user.id, date=date(2025, 3, 4), resting_heart_rate=53)

    stats = health_sleep_crud.get_resting_heart_rate_stats(user.id, _START, _END, db)

    assert stats is not None and stats.median == 51.5


def test_nights_without_a_rate_outside_the_range_or_of_another_user_are_not_counted(db, user, other):
    make_health_sleep(db, user.id, date=date(2025, 3, 3), resting_heart_rate=50)
    make_health_sleep(db, user.id, date=date(2025, 3, 4))
    make_health_sleep(db, user.id, date=date(2025, 2, 28), resting_heart_rate=90)
    make_health_sleep(db, user.id, date=date(2025, 3, 15), resting_heart_rate=90)
    make_health_sleep(db, other.id, date=date(2025, 3, 5), resting_heart_rate=90)

    stats = health_sleep_integration.get_resting_heart_rate_stats(user.id, _START, _END, db)

    assert stats is not None
    assert (stats.median, stats.nights, stats.latest_date) == (50.0, 1, date(2025, 3, 3))


def test_the_first_and_last_days_of_the_range_count(db, user):
    make_health_sleep(db, user.id, date=_START, resting_heart_rate=50)
    make_health_sleep(db, user.id, date=_END, resting_heart_rate=60)

    stats = health_sleep_crud.get_resting_heart_rate_stats(user.id, _START, _END, db)

    assert stats is not None and stats.nights == 2
