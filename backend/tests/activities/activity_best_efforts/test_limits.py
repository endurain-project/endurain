"""A limit on activity detail: what the best efforts routes leave out, and what stays as without one."""

from datetime import UTC, datetime, time, timedelta

import pytest

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
from modules.activities.activity_streams.constants import EffortKind
from tests._factories.activities import make_best_efforts, make_multisport
from tests._factories.users import limit_account

_Type = activity_constants.ActivityType

_TEN_K = EffortKind.DISTANCE_10K
_FIVE_S = EffortKind.POWER_5S
_DAYS = 30


def _days_ago(days: int, at: time = time(12)) -> datetime:
    """A moment of the UTC day the given number of days before today."""
    return datetime.combine(datetime.now(UTC).date() - timedelta(days=days), at, tzinfo=UTC)


@pytest.fixture
def limit(committed_sessions, people):
    """Return a function that sets one person's days of activity detail."""

    def run(days: int | None, person: str = "owner") -> None:
        limit_account(committed_sessions, getattr(people, person).id, activity_detail_days=days)

    return run


@pytest.fixture
def history(stored):
    """An activity older than the limit with the better time, and a newer one inside it."""
    old = stored({_TEN_K: 2000.0}, start=_days_ago(_DAYS + 10), distance=20000)
    new = stored({_TEN_K: 2600.0}, start=_days_ago(1))
    return old, new


def _everything(read, viewer, history):
    old, new = history
    return [
        read.activity(viewer, old.id).json(),
        read.activity(viewer, new.id).json(),
        read.detail(viewer, old.id).json()["best_efforts"],
        read.records(viewer).json(),
        read.history(viewer, "run_10k").json(),
        read.history(viewer, "run_longest").json(),
    ]


class TestWithoutALimit:
    @pytest.mark.parametrize("viewer", ["owner", "follower"])
    def test_no_limit_and_a_limit_of_zero_answer_the_same(self, read, limit, history, viewer):
        unlimited = _everything(read, viewer, history)

        limit(0)

        assert _everything(read, viewer, history) == unlimited
        assert unlimited[0]["detail_locked"] is False
        assert unlimited[0]["items"]
        assert len(unlimited[4]["items"]) == 2
        assert unlimited[4]["detail_days"] is None


@pytest.mark.parametrize("hide_start_time", [False, True])
@pytest.mark.parametrize("viewer", ["owner", "follower"])
class TestLockedActivity:
    def test_it_has_an_empty_page_that_says_rows_are_left_out(self, read, limit, stored, viewer, hide_start_time):
        locked = stored({_TEN_K: 2000.0}, start=_days_ago(_DAYS + 1, time.max), hide_start_time=hide_start_time)
        served = stored({_TEN_K: 2600.0}, start=_days_ago(_DAYS, time.min), hide_start_time=hide_start_time)
        limit(_DAYS)

        page = read.activity(viewer, locked.id).json()

        assert (page["items"], page["total"], page["next"], page["detail_locked"]) == ([], 0, None, True)
        assert read.detail(viewer, locked.id).json()["best_efforts"] == page
        assert read.activity(viewer, served.id).json()["detail_locked"] is False
        assert read.activity(viewer, served.id).json()["items"]

    def test_one_without_rows_has_nothing_locked(self, read, limit, stored, viewer, hide_start_time):
        locked = stored(start=_days_ago(_DAYS + 1), activity_type=_Type.WORKOUT.stored, hide_start_time=hide_start_time)
        limit(_DAYS)

        page = read.activity(viewer, locked.id).json()

        assert (page["total"], page["detail_locked"]) == (0, False)
        assert read.detail(viewer, locked.id).json()["best_efforts"] == page

    def test_a_leg_is_locked_by_the_start_of_its_multisport_activity(
        self, committed_sessions, people, read, limit, viewer, hide_start_time
    ):
        # The parent starts on the first day not served and its bike leg after midnight, on a day that is.
        with committed_sessions() as db:
            _, legs = make_multisport(
                db,
                people.owner.id,
                start=_days_ago(_DAYS + 1, time(23, 40)),
                visibility=activity_constants.ActivityVisibility.PUBLIC,
                hide_start_time=hide_start_time,
            )
            bike = legs[2]
            make_best_efforts(db, bike, {_TEN_K: 900.0})
            db.commit()
        assert bike.start_time > _days_ago(_DAYS, time.min)
        limit(_DAYS)

        page = read.activity(viewer, bike.id).json()

        assert (page["items"], page["detail_locked"]) == ([], True)
        assert read.listed("owner", "bike_10k") == []
        assert [effort["activity_id"] for effort in read.top(viewer, "bike")["bike_10k"]] == [str(bike.id)]


class TestWhatStays:
    @pytest.mark.parametrize("viewer", ["owner", "follower"])
    def test_records_and_ranks_are_equal_with_and_without_a_limit(self, read, limit, history, viewer):
        _, new = history
        records = read.records(viewer).json()
        page = read.activity(viewer, new.id).json()

        limit(_DAYS)

        assert read.records(viewer).json() == records
        assert read.activity(viewer, new.id).json() == page
        if viewer == "owner":
            assert {row["record_type"]: row["rank_when_set"] for row in page["items"]} == {
                "run_10k": 2,
                "run_longest": 2,
            }

    def test_the_followers_own_limit_changes_nothing(self, read, limit, history):
        unlimited = _everything(read, "follower", history)

        limit(1, "follower")

        assert _everything(read, "follower", history) == unlimited


class TestHistory:
    @pytest.mark.parametrize("record_type", ["run_10k", "run_longest"])
    def test_locked_activities_are_left_out_and_only_the_owner_learns_the_days(self, read, limit, history, record_type):
        _, new = history
        limit(_DAYS)

        own = read.history("owner", record_type).json()
        seen = read.history("follower", record_type).json()

        assert [item["activity_id"] for item in own["items"]] == [str(new.id)]
        assert [item["activity_id"] for item in seen["items"]] == [str(new.id)]
        assert (own["detail_days"], seen["detail_days"]) == (_DAYS, None)

    def test_slices_stay_full(self, read, limit, stored):
        served = [stored({_TEN_K: 2600.0}, start=_days_ago(days)) for days in (3, 2, 1)]
        for days in (_DAYS + 3, _DAYS + 2, _DAYS + 1):
            stored({_TEN_K: 2500.0}, start=_days_ago(days))
        limit(_DAYS)

        first = read.history("owner", "run_10k", num_records=2).json()
        last = read.history("owner", "run_10k", num_records=2, cursor=first["next_cursor"]).json()

        assert [item["activity_id"] for item in first["items"]] == [str(served[2].id), str(served[1].id)]
        assert ([item["activity_id"] for item in last["items"]], last["next_cursor"]) == ([str(served[0].id)], None)

    @pytest.mark.parametrize("record_type", ["run_10k", "run_longest"])
    def test_the_edge_of_the_limit_is_the_one_of_the_activity_itself(self, read, limit, stored, record_type):
        edge = [_days_ago(_DAYS, time.min), _days_ago(_DAYS + 1, time.max)]
        activities = [stored({_TEN_K: 2600.0}, start=start) for start in edge]
        limit(_DAYS)

        listed = read.listed("owner", record_type)

        assert listed == [
            str(activity.id)
            for activity in activities
            if not activity_integration.is_outside_detail_window(activity.start_time, _DAYS)
        ]
        assert listed == [str(activities[0].id)]
