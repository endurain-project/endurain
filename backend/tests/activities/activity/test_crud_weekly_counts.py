"""How active a user was in each local week, in days and in activities, against real PostgreSQL."""

from datetime import UTC, date, datetime, timedelta

import pytest

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.crud as activity_crud
from tests._factories.activities import make_activity_at, make_multisport
from tests._factories.users import make_user

_MONDAY, _SATURDAY, _SUNDAY = 0, 5, 6
_LATER = datetime(2026, 12, 1, tzinfo=UTC)
_TYPE = activity_constants.ActivityType
_VISIBILITY = activity_constants.ActivityVisibility


@pytest.fixture
def user(db):
    return make_user(db)


def _read(
    db, user, *, first_weekday_index=_MONDAY, activity_types=(), started_by=_LATER, is_owner=True, followee_ids=None
):
    return activity_crud.count_activity_per_local_week(
        user.id,
        db,
        first_weekday_index=first_weekday_index,
        activity_types=activity_types,
        started_by=started_by,
        user_is_owner=is_owner,
        followee_ids=followee_ids,
    )


def _weeks(db, user, **options):
    """Return the active days of each week by the week's first day."""
    return {week.week_start: week.active_day_count for week in _read(db, user, **options)}


def _activities(db, user, **options):
    """Return the activities of each week by the week's first day."""
    return {week.week_start: week.activity_count for week in _read(db, user, **options)}


class TestWeeks:
    def test_a_user_without_activities_has_no_active_week(self, db, user):
        assert _weeks(db, user) == {}

    @pytest.mark.parametrize(
        ("first_weekday_index", "expected"),
        [
            (_MONDAY, {date(2026, 7, 20): 2}),
            (_SATURDAY, {date(2026, 7, 25): 2}),
            (_SUNDAY, {date(2026, 7, 19): 1, date(2026, 7, 26): 1}),
        ],
    )
    def test_weeks_start_on_the_first_weekday(self, db, user, first_weekday_index, expected):
        make_activity_at(db, user.id, datetime(2026, 7, 25, 8, tzinfo=UTC))
        make_activity_at(db, user.id, datetime(2026, 7, 26, 8, tzinfo=UTC))

        assert _weeks(db, user, first_weekday_index=first_weekday_index) == expected

    @pytest.mark.parametrize("first_weekday_index", range(7))
    def test_every_first_weekday_starts_its_weeks_on_that_day(self, db, user, first_weekday_index):
        make_activity_at(db, user.id, datetime(2026, 7, 22, 8, tzinfo=UTC))

        (week_start,) = _weeks(db, user, first_weekday_index=first_weekday_index)

        assert week_start.weekday() == first_weekday_index
        assert week_start <= date(2026, 7, 22) < week_start + timedelta(days=7)

    def test_an_activity_counts_in_the_week_of_its_own_timezone(self, db, user):
        # Both start on Sunday 26 July in UTC; in Auckland (UTC+12) the second starts on Monday.
        make_activity_at(db, user.id, datetime(2026, 7, 26, 11, 30, tzinfo=UTC), timezone="Pacific/Auckland")
        make_activity_at(db, user.id, datetime(2026, 7, 26, 12, 30, tzinfo=UTC), timezone="Pacific/Auckland")

        assert _weeks(db, user) == {date(2026, 7, 20): 1, date(2026, 7, 27): 1}

    def test_weeks_are_oldest_first(self, db, user):
        for day in (22, 8, 15):
            make_activity_at(db, user.id, datetime(2026, 7, day, 8, tzinfo=UTC))

        assert list(_weeks(db, user)) == [date(2026, 7, 6), date(2026, 7, 13), date(2026, 7, 20)]


class TestDays:
    @pytest.mark.parametrize(
        ("days", "expected"), [((20, 20), 1), ((20, 22, 24), 3), ((20, 21, 22, 23, 24, 25, 26), 7)]
    )
    def test_a_day_counts_once_whatever_happened_on_it(self, db, user, days, expected):
        for index, day in enumerate(days):
            make_activity_at(db, user.id, datetime(2026, 7, day, 6 + index, tzinfo=UTC))

        assert _weeks(db, user) == {date(2026, 7, 20): expected}

    @pytest.mark.parametrize(
        "activity_types", [(), (_TYPE.RUN,), (_TYPE.RUN, _TYPE.RIDE), (_TYPE.MULTISPORT,)], ids=len
    )
    def test_a_multisport_activity_is_one_day_for_its_own_type_and_its_legs(self, db, user, activity_types):
        make_multisport(db, user.id, start=datetime(2026, 7, 22, 8, tzinfo=UTC))

        assert _weeks(db, user, activity_types=activity_types) == {date(2026, 7, 20): 1}

    def test_a_type_that_was_not_asked_for_does_not_count(self, db, user):
        make_multisport(db, user.id, start=datetime(2026, 7, 22, 8, tzinfo=UTC))

        assert _weeks(db, user, activity_types=(_TYPE.HIKE,)) == {}


class TestActivities:
    def test_every_activity_of_a_day_counts(self, db, user):
        for hour in (6, 12, 18):
            make_activity_at(db, user.id, datetime(2026, 7, 20, hour, tzinfo=UTC))

        assert _activities(db, user) == {date(2026, 7, 20): 3}

    @pytest.mark.parametrize(
        "activity_types", [(), (_TYPE.RUN,), (_TYPE.RUN, _TYPE.RIDE), (_TYPE.MULTISPORT,)], ids=len
    )
    def test_a_multisport_activity_is_one_activity_however_many_legs_match(self, db, user, activity_types):
        make_multisport(db, user.id, start=datetime(2026, 7, 22, 8, tzinfo=UTC))

        assert _activities(db, user, activity_types=activity_types) == {date(2026, 7, 20): 1}

    def test_only_what_the_viewer_may_see_counts(self, db, user):
        make_activity_at(db, user.id, datetime(2026, 7, 22, 8, tzinfo=UTC), visibility=_VISIBILITY.PUBLIC)
        make_activity_at(db, user.id, datetime(2026, 7, 22, 12, tzinfo=UTC), visibility=_VISIBILITY.PRIVATE)

        assert _activities(db, user, is_owner=False) == {date(2026, 7, 20): 1}
        assert _activities(db, user) == {date(2026, 7, 20): 2}


class TestWhatCounts:
    def test_a_hidden_activity_counts_for_nobody(self, db, user):
        make_activity_at(db, user.id, datetime(2026, 7, 22, 8, tzinfo=UTC), is_hidden=True)

        assert _weeks(db, user) == {}

    def test_an_activity_that_has_not_started_does_not_count(self, db, user):
        start = datetime(2026, 7, 22, 8, tzinfo=UTC)
        make_activity_at(db, user.id, start)

        assert _weeks(db, user, started_by=start - timedelta(seconds=1)) == {}
        assert _weeks(db, user, started_by=start) == {date(2026, 7, 20): 1}

    def test_another_users_activity_does_not_count(self, db, user):
        make_activity_at(db, make_user(db).id, datetime(2026, 7, 22, 8, tzinfo=UTC))

        assert _weeks(db, user) == {}


class TestAnotherViewer:
    @pytest.mark.parametrize(
        "fields",
        [
            {"visibility": _VISIBILITY.PRIVATE},
            {"visibility": _VISIBILITY.FOLLOWERS},
            {"visibility": _VISIBILITY.PUBLIC, "hide_start_time": True},
            {"visibility": _VISIBILITY.PUBLIC, "strava_activity_id": 1},
        ],
        ids=["private", "followers only", "start time hidden", "live Strava data"],
    )
    def test_what_the_viewer_may_not_see_or_date_counts_for_the_owner_only(self, db, user, fields):
        make_activity_at(db, user.id, datetime(2026, 7, 22, 8, tzinfo=UTC), **fields)

        assert _weeks(db, user, is_owner=False) == {}
        assert _weeks(db, user) == {date(2026, 7, 20): 1}

    def test_a_follower_counts_the_followers_only_activities(self, db, user):
        make_activity_at(db, user.id, datetime(2026, 7, 22, 8, tzinfo=UTC), visibility=_VISIBILITY.FOLLOWERS)

        assert _weeks(db, user, is_owner=False, followee_ids=[user.id]) == {date(2026, 7, 20): 1}

    def test_a_public_activity_counts(self, db, user):
        make_activity_at(db, user.id, datetime(2026, 7, 22, 8, tzinfo=UTC), visibility=_VISIBILITY.PUBLIC)

        assert _weeks(db, user, is_owner=False) == {date(2026, 7, 20): 1}


def test_a_week_is_read_as_a_contract(db, user):
    for hour in (8, 12):
        make_activity_at(db, user.id, datetime(2026, 7, 22, hour, tzinfo=UTC))

    assert _read(db, user) == [
        activity_contracts.ActiveWeek(week_start=date(2026, 7, 20), active_day_count=1, activity_count=2)
    ]
