"""The resting heart rates of a date range, on the real database."""

from datetime import date

import pytest

import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.crud as health_data_sources_crud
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


def test_a_range_without_a_resting_heart_rate_has_no_nights(db, user):
    make_health_sleep(db, user.id, date=date(2025, 3, 5))

    assert health_sleep_integration.list_resting_heart_rates(user.id, _START, _END, db) == []


def test_the_nights_are_listed_oldest_first_with_their_rate(db, user):
    for day, rate in ((9, 70), (3, 50), (6, 51)):
        make_health_sleep(db, user.id, date=date(2025, 3, day), resting_heart_rate=rate)

    nights = health_sleep_integration.list_resting_heart_rates(user.id, _START, _END, db)

    assert nights == [(date(2025, 3, 3), 50.0), (date(2025, 3, 6), 51.0), (date(2025, 3, 9), 70.0)]


def test_nights_without_a_rate_outside_the_range_or_of_another_user_are_not_listed(db, user, other):
    make_health_sleep(db, user.id, date=date(2025, 3, 3), resting_heart_rate=50)
    make_health_sleep(db, user.id, date=date(2025, 3, 4))
    make_health_sleep(db, user.id, date=date(2025, 2, 28), resting_heart_rate=90)
    make_health_sleep(db, user.id, date=date(2025, 3, 15), resting_heart_rate=90)
    make_health_sleep(db, other.id, date=date(2025, 3, 5), resting_heart_rate=90)

    nights = health_sleep_integration.list_resting_heart_rates(user.id, _START, _END, db)

    assert nights == [(date(2025, 3, 3), 50.0)]


def test_the_first_and_last_days_of_the_range_count(db, user):
    make_health_sleep(db, user.id, date=_START, resting_heart_rate=50)
    make_health_sleep(db, user.id, date=_END, resting_heart_rate=60)

    nights = health_sleep_integration.list_resting_heart_rates(user.id, _START, _END, db)

    assert [night for night, _ in nights] == [_START, _END]


def test_without_a_start_every_night_up_to_the_end_is_listed(db, user):
    make_health_sleep(db, user.id, date=date(2020, 1, 1), resting_heart_rate=55)
    make_health_sleep(db, user.id, date=date(2025, 3, 3), resting_heart_rate=50)
    make_health_sleep(db, user.id, date=date(2025, 3, 15), resting_heart_rate=90)

    nights = health_sleep_integration.list_resting_heart_rates(user.id, None, _END, db)

    assert nights == [(date(2020, 1, 1), 55.0), (date(2025, 3, 3), 50.0)]


def test_a_night_two_sources_recorded_is_listed_once_with_the_rate_of_the_first_in_the_users_order(db, user):
    night = date(2025, 3, 3)
    make_health_sleep(db, user.id, date=night, resting_heart_rate=50)
    garmin = make_health_sleep(db, user.id, date=night, resting_heart_rate=60, source="garmin")
    make_health_sleep(db, user.id, date=date(2025, 3, 4), resting_heart_rate=61, source="garmin")

    assert health_sleep_integration.list_resting_heart_rates(user.id, _START, _END, db) == [
        (night, 50.0),
        (date(2025, 3, 4), 61.0),
    ]

    health_data_sources_crud.edit_priority(
        user.id, health_data_sources_constants.HealthMetric.SLEEP, [garmin.data_source_id], db, if_match="*"
    )

    assert health_sleep_integration.list_resting_heart_rates(user.id, _START, _END, db) == [
        (night, 60.0),
        (date(2025, 3, 4), 61.0),
    ]


def test_a_night_whose_first_source_has_no_rate_has_none(db, user):
    night = date(2025, 3, 3)
    make_health_sleep(db, user.id, date=night)
    make_health_sleep(db, user.id, date=night, resting_heart_rate=60, source="garmin")

    assert health_sleep_integration.list_resting_heart_rates(user.id, _START, _END, db) == []
