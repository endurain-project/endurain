"""Which records an activity that was just stored beat, as the owner is told of them."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

import modules.activities.activity.constants as activity_constants
import modules.activities.activity_best_efforts.integration_service as activity_best_efforts_integration
from modules.activities.activity_streams.constants import EffortKind
from tests._factories.activities import make_activity, make_best_efforts, make_multisport
from tests._factories.users import make_user

_Record = activity_constants.RecordType
_Type = activity_constants.ActivityType

_FIVE_K = EffortKind.DISTANCE_5K
_TEN_K = EffortKind.DISTANCE_10K


@pytest.fixture
def owner(db):
    return make_user(db)


@pytest.fixture
def run(db, owner):
    """Return a function that stores one of the owner's runs with best efforts, some days ago."""

    def make(efforts=None, *, days_ago: float = 0, **overrides):
        start = datetime.now(UTC) - timedelta(days=days_ago, hours=1)
        activity = make_activity(
            db, owner.id, start_time=start, end_time=start + timedelta(minutes=50), **{"distance": 0, **overrides}
        )
        if efforts:
            make_best_efforts(db, activity, efforts)
        return activity

    return make


def _beaten(activity, db):
    return activity_best_efforts_integration.list_newly_beaten_records(activity.id, db)


def test_the_records_it_beat_come_with_the_one_that_says_the_most_first(db, run):
    run({_FIVE_K: 1300.0, _TEN_K: 2700.0}, days_ago=30, distance=10_500)
    new = run({_FIVE_K: 1200.0, _TEN_K: 2600.0}, distance=11_000)

    assert _beaten(new, db) == [_Record.RUN_10K, _Record.RUN_5K, _Record.RUN_LONGEST]


def test_a_second_place_beats_no_record(db, run):
    run({_FIVE_K: 1200.0}, days_ago=30)

    assert _beaten(run({_FIVE_K: 1300.0}), db) == []


def test_a_first_effort_beats_nothing(db, run):
    assert _beaten(run({_FIVE_K: 1200.0}, distance=11_000), db) == []


def test_a_record_that_a_later_activity_already_beat_is_not_new(db, run):
    run({_FIVE_K: 1300.0}, days_ago=30)
    late = run({_FIVE_K: 1200.0}, days_ago=2)
    run({_FIVE_K: 1100.0}, days_ago=1)

    assert _beaten(late, db) == []


@pytest.mark.parametrize(("days_ago", "beaten"), [(6.9, [_Record.RUN_5K]), (7.1, [])])
def test_an_activity_done_more_than_a_week_ago_beats_no_new_record(db, run, days_ago, beaten):
    run({_FIVE_K: 1300.0}, days_ago=30)

    assert _beaten(run({_FIVE_K: 1200.0}, days_ago=days_ago), db) == beaten


def test_a_multisport_activity_beats_what_its_legs_beat_but_not_with_one_leg_over_another(db, owner, run):
    legs = [{"activity_type": _Type.RUN.stored, "distance": 0, "minutes": 45} for _ in range(2)]
    parent, (first, second) = make_multisport(db, owner.id, legs=legs, start=datetime.now(UTC) - timedelta(hours=2))
    make_best_efforts(db, first, {_FIVE_K: 1300.0, _TEN_K: 2700.0})
    make_best_efforts(db, second, {_FIVE_K: 1200.0, _TEN_K: 2600.0})
    run({_TEN_K: 2800.0}, days_ago=30)

    assert _beaten(parent, db) == [_Record.RUN_10K]


def test_an_activity_that_is_gone_or_hidden_from_everyone_beat_nothing(db, run):
    run({_FIVE_K: 1300.0}, days_ago=30)
    hidden = run({_FIVE_K: 1200.0}, is_hidden=True)

    assert _beaten(hidden, db) == []
    assert activity_best_efforts_integration.list_newly_beaten_records(uuid.uuid4(), db) == []
