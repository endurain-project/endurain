"""The one weight of a day that other modules read, when several sources recorded one."""

from datetime import date

import pytest

import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.crud as health_data_sources_crud
import modules.health.health_weight.integration_service as health_weight_integration
from tests._factories.health import make_health_weight
from tests._factories.users import make_user

_FIRST, _LAST = date(2025, 3, 1), date(2025, 3, 8)


@pytest.fixture
def user(db):
    return make_user(db)


@pytest.fixture
def garmin(db, user):
    """Two days with a manual and a Garmin Connect weight each; returns the Garmin Connect source."""
    for day, manual, provider in ((_FIRST, 70.0, 80.0), (_LAST, 71.0, 81.0)):
        make_health_weight(db, user.id, date=day, weight_kg=manual)
        source = make_health_weight(db, user.id, date=day, weight_kg=provider, source="garmin").data_source_id
    return source


def _put_first(db, user, source):
    weight = health_data_sources_constants.HealthMetric.WEIGHT
    health_data_sources_crud.edit_priority(user.id, weight, [source], db, if_match="*")


def test_the_latest_weight_is_the_newest_days_first_source_in_the_users_order(db, user, garmin):
    assert health_weight_integration.get_latest_health_weight(user.id, _LAST, db).weight_kg == 71.0

    _put_first(db, user, garmin)

    assert health_weight_integration.get_latest_health_weight(user.id, _LAST, db).weight_kg == 81.0
    assert health_weight_integration.get_latest_health_weight(user.id, date(2025, 3, 7), db).weight_kg == 80.0


def test_a_newer_day_of_a_later_source_beats_an_older_day_of_the_first(db, user, garmin):
    make_health_weight(db, user.id, date=date(2025, 3, 9), weight_kg=82.0, source="garmin")

    assert health_weight_integration.get_latest_health_weight(user.id, date(2025, 3, 9), db).weight_kg == 82.0


def test_the_weights_are_listed_once_per_day_with_the_first_source_in_the_users_order(db, user, garmin):
    def listed():
        return [(weight.date, weight.weight_kg) for weight in health_weight_integration.list_health_weight(user.id, db)]

    assert listed() == [(_FIRST, 70.0), (_LAST, 71.0)]

    _put_first(db, user, garmin)

    assert listed() == [(_FIRST, 80.0), (_LAST, 81.0)]
