"""How far back an account whose activity detail is limited reads its training load."""

from datetime import UTC, date, datetime, time, timedelta

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
from tests._factories.activities import make_activity, make_multisport
from tests._factories.training import make_threshold, recompute_loads
from tests._factories.users import limit_account, make_user

_URL = f"{core_config.ROOT_PATH}/training/load"
_RIDE = activity_constants.ActivityType.RIDE.stored
_DAYS = 30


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
