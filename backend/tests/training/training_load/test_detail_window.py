"""How far back an account whose activity detail is limited reads its training load."""

from datetime import UTC, date, datetime, time, timedelta

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.training.training_load.crud as crud
from tests._factories.activities import make_activity, make_multisport
from tests._factories.training import make_threshold, recompute_loads
from tests._factories.users import limit_account, make_user

_URL = f"{core_config.ROOT_PATH}/training/load"
_RIDE = activity_constants.ActivityType.RIDE.stored
_YOGA = activity_constants.ActivityType.YOGA.stored
_HIKE = activity_constants.ActivityType.HIKE.stored
_DAYS = 30

_LOCKED_WEEK = {
    "detail_locked": True,
    "load": None,
    "change_percent": None,
    "previous_loads": None,
}
_LOCKED_TREND = {"detail_locked": True, "change_percent": None, "average_load": None}


def _today() -> date:
    return datetime.now(UTC).date()


def _window(first: int, last: int = 0) -> dict[str, str]:
    """The query of a window between two numbers of days before today."""
    return {
        "start_date": (_today() - timedelta(days=first)).isoformat(),
        "end_date": (_today() - timedelta(days=last)).isoformat(),
    }


@pytest.fixture
def user(committed_sessions):
    """An athlete with an FTP and a ride every tenth day of the last 90."""
    with committed_sessions() as db:
        created = make_user(db, timezone="UTC")
        make_threshold(db, created.id, metric="ftp", sport="bike", value=250, effective_from=date(2024, 1, 1))
        for days_ago in range(0, 90, 10):
            _ride(db, created, days_ago)
        db.commit()
        recompute_loads(db, created.id)
    return created


@pytest.fixture
def me(sign_in, user):
    return sign_in(user)


def _ride(db, user, days_ago):
    start = datetime.combine(_today() - timedelta(days=days_ago), time(0), tzinfo=UTC)
    return make_activity(
        db,
        user.id,
        activity_type=_RIDE,
        start_time=start,
        end_time=start + timedelta(hours=1),
        normalized_power=200 + days_ago,
    )


def _series(me, first, last=0):
    response = me.client.get(_URL, params=_window(first, last))
    assert response.status_code == 200
    return response.json()


class TestSeries:
    @pytest.mark.parametrize("detail_days", [None, 0])
    def test_without_a_limit_every_day_is_served(self, me, user, committed_sessions, detail_days):
        limit_account(committed_sessions, user.id, activity_detail_days=detail_days)

        body = _series(me, 89)

        assert len(body["days"]) == 90
        assert (body["locked_through"], body["detail_days"]) == (None, None)

    def test_a_window_across_the_limit_leaves_out_the_older_days_and_keeps_the_values_of_the_others(
        self, me, user, committed_sessions
    ):
        whole = _series(me, 89)
        limit_account(committed_sessions, user.id, activity_detail_days=_DAYS)

        body = _series(me, 89)

        # Today and the 30 days before it, with what the whole history gave them.
        assert body["days"] == whole["days"][-(_DAYS + 1) :]
        assert body["days"][0]["fitness"] > 0
        assert body["locked_through"] == (_today() - timedelta(days=_DAYS + 1)).isoformat()
        assert body["detail_days"] == _DAYS
        assert (body["start_date"], body["end_date"]) == (whole["start_date"], whole["end_date"])

    def test_the_types_of_a_day_left_out_are_nowhere_and_those_of_the_others_do_not_change(
        self, me, user, committed_sessions
    ):
        with committed_sessions() as db:
            for days_ago, activity_type in ((_DAYS + 1, _YOGA), (_DAYS, _HIKE)):
                start = datetime.combine(_today() - timedelta(days=days_ago), time(0), tzinfo=UTC)
                make_activity(
                    db, user.id, activity_type=activity_type, start_time=start, end_time=start + timedelta(hours=1)
                )
            db.commit()
            recompute_loads(db, user.id)
        whole = _series(me, 89)
        limit_account(committed_sessions, user.id, activity_detail_days=_DAYS)

        response = me.client.get(_URL, params=_window(89))

        assert "yoga" in str(whole)
        assert "yoga" not in response.text
        days = response.json()["days"]
        assert days == whole["days"][-(_DAYS + 1) :]
        assert [part["activity_type"] for part in days[0]["by_type"]] == ["ride", "hike"]

    def test_a_window_inside_the_limit_is_served_whole(self, me, user, committed_sessions):
        limit_account(committed_sessions, user.id, activity_detail_days=_DAYS)

        body = _series(me, _DAYS)

        assert len(body["days"]) == _DAYS + 1
        assert (body["locked_through"], body["detail_days"]) == (None, None)

    def test_a_window_before_the_limit_has_no_days_and_keeps_its_dates(self, me, user, committed_sessions):
        limit_account(committed_sessions, user.id, activity_detail_days=_DAYS)
        window = _window(60, 50)

        body = _series(me, 60, 50)

        assert body["days"] == []
        assert (body["start_date"], body["end_date"]) == (window["start_date"], window["end_date"])
        assert (body["locked_through"], body["detail_days"]) == (window["end_date"], _DAYS)


class TestWeekAndTrend:
    """The numbers of the 7 days before the last day of the window and of the 4-week trend."""

    @pytest.fixture
    def store(self, committed_sessions, user):
        """Store the daily loads of the user, given by numbers of days before today."""

        def run(loads):
            with committed_sessions() as db:
                crud.replace_days(user.id, {_today() - timedelta(days=n): load for n, load in loads.items()}, {}, db)
                db.commit()

        return run

    @staticmethod
    def _loads(history):
        return {days_ago: 10.0 + days_ago % 9 for days_ago in range(history + 1)}

    @pytest.mark.parametrize(
        ("history", "last", "detail_days", "week_locked", "trend_locked"),
        [
            pytest.param(200, 0, 28, True, True, id="the day the trend compares with is hidden"),
            pytest.param(200, 0, 29, True, False, id="the day the trend compares with is served"),
            pytest.param(200, 0, 34, True, False, id="the oldest day of the previous weeks is hidden"),
            pytest.param(200, 0, 35, False, False, id="the oldest day of the previous weeks is served"),
            pytest.param(200, 5, 33, True, True, id="an earlier window, one day short for the trend"),
            pytest.param(200, 5, 34, True, False, id="an earlier window, enough for the trend"),
            pytest.param(200, 5, 39, True, False, id="an earlier window, one day short for the week"),
            pytest.param(200, 5, 40, False, False, id="an earlier window, enough for the week"),
            pytest.param(20, 0, 19, True, False, id="a short history that starts on a hidden day"),
            pytest.param(20, 0, 20, False, False, id="a short history that starts on a served day"),
            pytest.param(20, 0, 25, False, False, id="a short history inside the limit"),
            pytest.param(20, 0, 30, False, False, id="a short history, the day the trend compares with is served"),
            pytest.param(3, 0, 6, True, False, id="no previous weeks, the first of the 7 days is hidden"),
            pytest.param(3, 0, 7, False, False, id="no previous weeks, the 7 days are served"),
        ],
    )
    def test_each_is_whole_or_withheld_by_the_oldest_day_it_reads(
        self, me, user, committed_sessions, store, history, last, detail_days, week_locked, trend_locked
    ):
        store(self._loads(history))
        whole = _series(me, last, last)
        limit_account(committed_sessions, user.id, activity_detail_days=detail_days)

        body = _series(me, last, last)

        assert body["week"] == (_LOCKED_WEEK if week_locked else whole["week"])
        assert body["trend"] == (_LOCKED_TREND if trend_locked else whole["trend"])
        assert (whole["week"]["detail_locked"], whole["trend"]["detail_locked"]) == (False, False)
        assert (whole["trend"]["average_load"] is not None) == (history >= 42)

    @pytest.mark.parametrize(("detail_days", "locked"), [(6, True), (7, False)])
    def test_without_any_load_the_week_still_reads_its_7_days(
        self, me, user, committed_sessions, store, detail_days, locked
    ):
        store({})
        limit_account(committed_sessions, user.id, activity_detail_days=detail_days)

        week = _series(me, 0)["week"]

        served = {"detail_locked": False, "load": 0.0, "change_percent": None, "previous_loads": []}
        assert week == (_LOCKED_WEEK if locked else served)

    @pytest.mark.parametrize("first", [0, 89])
    @pytest.mark.parametrize("detail_days", [None, 0])
    def test_without_a_limit_both_are_served_whatever_the_window(
        self, me, user, committed_sessions, store, detail_days, first
    ):
        store(dict.fromkeys(range(201), 10.0))
        limit_account(committed_sessions, user.id, activity_detail_days=detail_days)

        body = _series(me, first)

        assert body["week"] == {
            "detail_locked": False,
            "load": 70.0,
            "change_percent": 0.0,
            "previous_loads": [70.0] * 4,
        }
        assert body["trend"] == {"detail_locked": False, "change_percent": 0.0, "average_load": 10.0}

    def test_a_window_before_the_limit_answers_the_same_whatever_the_hidden_days_hold(
        self, me, user, committed_sessions, store
    ):
        limit_account(committed_sessions, user.id, activity_detail_days=_DAYS)
        loads = self._loads(200)
        store(loads)
        body = _series(me, 60, 50)

        store({days_ago: load * 3 if days_ago > _DAYS else load for days_ago, load in loads.items()})

        assert _series(me, 60, 50) == body
        assert (body["days"], body["week"], body["trend"]) == ([], _LOCKED_WEEK, _LOCKED_TREND)

    @pytest.mark.parametrize("detail_days", [28, 35])
    def test_the_hidden_days_change_neither_a_withheld_number_nor_the_week(
        self, me, user, committed_sessions, store, detail_days
    ):
        limit_account(committed_sessions, user.id, activity_detail_days=detail_days)
        loads = self._loads(200)
        store(loads)
        before = _series(me, 89)

        store({days_ago: load * 3 if days_ago > detail_days else load for days_ago, load in loads.items()})
        after = _series(me, 89)

        assert after["week"] == before["week"]
        assert [body["week"]["detail_locked"] for body in (before, after)] == [detail_days == 28] * 2
        if detail_days == 28:
            assert (before["trend"], after["trend"]) == (_LOCKED_TREND, _LOCKED_TREND)


class TestActivity:
    @pytest.fixture
    def arrange(self, committed_sessions, user):
        def run(step):
            with committed_sessions() as db:
                result = step(db)
                db.commit()
            limit_account(committed_sessions, user.id, activity_detail_days=_DAYS)
            return result

        return run

    def test_the_load_of_a_locked_activity_is_withheld_with_all_that_explains_it(self, me, user, arrange):
        ride = arrange(lambda db: _ride(db, user, _DAYS + 1))

        response = me.client.get(f"{_URL}/activities/{ride.id}")

        assert response.status_code == 200
        assert response.json() == {
            "activity_id": str(ride.id),
            "detail_locked": True,
            "load": None,
            "intensity_factor": None,
            "method": None,
            "threshold_metric": None,
            "threshold_value": None,
            "threshold_source": None,
            "missing_thresholds": [],
        }

    def test_the_load_of_an_activity_inside_the_limit_is_served(self, me, user, arrange):
        ride = arrange(lambda db: _ride(db, user, _DAYS))

        body = me.client.get(f"{_URL}/activities/{ride.id}").json()

        assert body["detail_locked"] is False
        assert (body["method"], body["threshold_value"]) == ("power", 250.0)
        assert body["load"] > 0

    def test_a_multisport_activity_and_its_legs_are_locked_by_the_start_of_the_first(self, me, user, arrange):
        start = datetime.combine(_today() - timedelta(days=_DAYS + 1), time(23), tzinfo=UTC)
        legs = [{"activity_type": _RIDE, "distance": 1000, "minutes": 90, "normalized_power": 200}] * 2
        parent, (first, second) = arrange(lambda db: make_multisport(db, user.id, start=start, legs=legs))

        bodies = [me.client.get(f"{_URL}/activities/{each.id}").json() for each in (parent, first, second)]

        assert second.start_time.date() > parent.start_time.date()
        assert [(body["detail_locked"], body["load"]) for body in bodies] == [(True, None)] * 3

    def test_another_users_locked_activity_is_still_404(self, me, user, arrange, committed_sessions):
        def step(db):
            other = make_user(db, timezone="UTC", activity_detail_days=_DAYS)
            return _ride(db, other, _DAYS + 1)

        ride = arrange(step)

        assert me.client.get(f"{_URL}/activities/{ride.id}").status_code == 404


class TestActivities:
    @pytest.mark.parametrize("detail_days", [None, 0])
    def test_without_a_limit_every_load_is_served(self, me, user, committed_sessions, detail_days):
        limit_account(committed_sessions, user.id, activity_detail_days=detail_days)

        items = me.client.get(f"{_URL}/activities").json()["items"]

        assert len(items) == 9
        assert all(item["load"] > 0 and item["detail_locked"] is False for item in items)

    def test_the_loads_outside_the_limit_are_withheld_and_the_others_keep_their_values(
        self, me, user, committed_sessions
    ):
        whole = me.client.get(f"{_URL}/activities").json()["items"]
        limit_account(committed_sessions, user.id, activity_detail_days=_DAYS)

        items = me.client.get(f"{_URL}/activities").json()["items"]

        # The rides of today and of 10, 20 and 30 days ago.
        assert items[:4] == whole[:4]
        assert [item["activity_id"] for item in items] == [item["activity_id"] for item in whole]
        for item in items[4:]:
            assert item.pop("activity_id")
            assert item.pop("detail_locked") is True
            assert item.pop("missing_thresholds") == []
            assert set(item.values()) == {None}
