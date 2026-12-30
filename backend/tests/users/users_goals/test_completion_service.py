"""The ``completed_goals`` of an activity read: which activity reaches a goal, for whom, and after which changes."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import event

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.users.users_goals.integration_service as goals_integration
import modules.users.users_goals.schema as goals_schema
import modules.users.users_privacy_settings.crud as privacy_crud
import modules.users.users_privacy_settings.schema as privacy_schema
from tests._factories.activities import make_activity, make_multisport
from tests._factories.followers import make_follow
from tests._factories.goals import make_goal
from tests._factories.users import limit_account, make_user

_Visibility = activity_constants.ActivityVisibility
_Type = activity_constants.ActivityType
_ACTIVITIES = f"{core_config.ROOT_PATH}/activities"
#: Before every activity of these tests.
_LONG_AGO = datetime(2024, 1, 1, tzinfo=UTC)
_WEEKLY_RUN = {"interval": "weekly", "activity_type": "run", "goal_type": "distance"}


def _at(day: int, hour: int = 8) -> datetime:
    """An hour of March 2025, whose Mondays are the 3rd, 10th, 17th, 24th and 31st."""
    return datetime(2025, 3, day, hour, tzinfo=UTC)


def _share_goals(db, user_id) -> None:
    privacy_crud.edit_user_privacy_settings(
        user_id, privacy_schema.UserPrivacySettingsUpdate(goal_completions_shared=True), db, if_match="*"
    )


@pytest.fixture
def people(committed_sessions):
    """An owner whose week starts on Monday and who shares their goals, an accepted follower and a stranger."""
    with committed_sessions() as db:
        owner = make_user(db, timezone="UTC", first_day_of_week="monday")
        follower = make_user(db, timezone="UTC")
        stranger = make_user(db, timezone="UTC")
        make_follow(db, follower.id, owner.id, accepted=True)
        _share_goals(db, owner.id)
        db.commit()
    return SimpleNamespace(owner=owner, follower=follower, stranger=stranger)


@pytest.fixture
def goal(committed_sessions, people) -> Callable[..., goals_schema.UserGoalRead]:
    """Return a function that commits one of the owner's goals, made long ago: a weekly 20 km of running by default."""

    def make(created_at: datetime = _LONG_AGO, **overrides: object) -> goals_schema.UserGoalRead:
        with committed_sessions() as db:
            made = make_goal(db, people.owner.id, created_at=created_at, **{"goal_distance": 20000, **overrides})
            db.commit()
        return made

    return make


@pytest.fixture
def run(committed_sessions, people):
    """Return a function that commits one of the owner's 10 km runs, public unless told otherwise."""

    def make(start: datetime, **overrides: object):
        fields = {"visibility": _Visibility.PUBLIC, "end_time": start + timedelta(hours=1), **overrides}
        with committed_sessions() as db:
            activity = make_activity(db, people.owner.id, start_time=start, **fields)
            db.commit()
        return activity

    return make


@pytest.fixture
def read(sign_in, people):
    """Return the reads that carry the goals, each as one of the people, signed in once."""
    clients: dict[str, object] = {}

    def client(viewer: str):
        if viewer not in clients:
            clients[viewer] = sign_in(getattr(people, viewer)).client
        return clients[viewer]

    def feed(viewer: str) -> dict[str, list[dict[str, str]]]:
        """The completed goals of each activity on a feed, by activity id."""
        scope = "mine" if viewer == "owner" else "following"
        response = client(viewer).get(f"{_ACTIVITIES}/feed", params={"scope": scope})
        assert response.status_code == 200, response.text
        return {item["id"]: item["completed_goals"] for item in response.json()["items"]}

    def one(viewer: str, activity_id) -> list[dict[str, str]]:
        response = client(viewer).get(f"{_ACTIVITIES}/{activity_id}")
        assert response.status_code == 200, response.text
        return response.json()["completed_goals"]

    return SimpleNamespace(client=client, feed=feed, one=one)


class TestWhichActivity:
    def test_the_activity_that_reaches_the_target_completes_the_goal_and_no_other(self, goal, run, read):
        goal()
        before, reaching, after = run(_at(10)), run(_at(12)), run(_at(14))

        assert read.feed("owner") == {str(before.id): [], str(reaching.id): [_WEEKLY_RUN], str(after.id): []}

    def test_a_total_just_below_the_target_completes_nothing(self, goal, run, read):
        goal(goal_distance=20001)
        runs = [run(_at(10)), run(_at(12))]

        assert read.feed("owner") == {str(activity.id): [] for activity in runs}

    def test_each_period_has_its_own(self, goal, run, read):
        goal(goal_distance=10000)
        sunday, monday = run(_at(16)), run(_at(17))

        assert read.feed("owner") == {str(sunday.id): [_WEEKLY_RUN], str(monday.id): [_WEEKLY_RUN]}

    def test_the_week_starts_on_the_owners_first_day(self, committed_sessions, sign_in):
        with committed_sessions() as db:
            user = make_user(db, timezone="UTC", first_day_of_week="sunday")
            make_goal(db, user.id, created_at=_LONG_AGO, goal_distance=20000)
            saturday, sunday, monday = (make_activity(db, user.id, start_time=_at(day)) for day in (15, 16, 17))
            db.commit()

        items = sign_in(user).client.get(f"{_ACTIVITIES}/feed", params={"scope": "mine"}).json()["items"]

        assert {item["id"]: item["completed_goals"] for item in items} == {
            str(saturday.id): [],
            str(sunday.id): [],
            str(monday.id): [_WEEKLY_RUN],
        }

    def test_the_day_is_the_activitys_own(self, goal, run, read):
        goal(interval="daily", goal_distance=20000)
        # 23:00 UTC on the 10th is already the 11th in Tokyo.
        late = run(_at(10, 23), timezone="Asia/Tokyo")
        next_day = run(_at(11, 1), timezone="Asia/Tokyo")

        assert read.feed("owner") == {
            str(late.id): [],
            str(next_day.id): [{**_WEEKLY_RUN, "interval": "daily"}],
        }

    def test_two_activities_that_start_together_complete_it_once(self, goal, run, read):
        goal(goal_distance=10000)
        together = [run(_at(10)), run(_at(10))]

        assert sorted(len(goals) for goals in read.feed("owner").values()) == [0, 1]
        assert len(together) == 2

    @pytest.mark.parametrize(
        ("goal_type", "target", "fields"),
        [
            ("calories", {"goal_calories": 500}, {"calories": 250}),
            ("activities", {"goal_activities_number": 2}, {}),
            ("distance", {"goal_distance": 20000}, {}),
            ("elevation", {"goal_elevation": 300}, {"elevation_gain": 150}),
            ("duration", {"goal_duration": 7200}, {}),
        ],
    )
    def test_every_metric_counts(self, goal, run, read, goal_type, target, fields):
        goal(goal_type=goal_type, **{"goal_distance": None, **target})
        run(_at(10), **fields)
        second = run(_at(11), **fields)

        assert read.feed("owner")[str(second.id)] == [{**_WEEKLY_RUN, "goal_type": goal_type}]

    def test_an_activity_without_the_value_completes_nothing(self, goal, run, read):
        goal(goal_type="calories", goal_calories=1, goal_distance=None)
        activity = run(_at(10), calories=None)

        assert read.one("owner", activity.id) == []

    def test_only_the_activity_types_of_the_goal_count(self, goal, run, read):
        goal()
        run(_at(10), activity_type=_Type.RIDE.stored, distance=90000)
        strength = run(_at(11), activity_type=_Type.STRENGTH_TRAINING.stored)
        goal(activity_type="strength", goal_type="activities", goal_activities_number=1, goal_distance=None)
        first = run(_at(12))

        feed = read.feed("owner")

        assert feed[str(first.id)] == []
        assert feed[str(strength.id)] == [
            {"interval": "weekly", "activity_type": "strength", "goal_type": "activities"}
        ]

    def test_several_goals_list_the_longest_period_first(self, goal, run, read):
        for interval in ("daily", "yearly", "weekly", "monthly"):
            goal(interval=interval, goal_distance=10000)
        activity = run(_at(10))

        assert [completed["interval"] for completed in read.one("owner", activity.id)] == [
            "yearly",
            "monthly",
            "weekly",
            "daily",
        ]

    def test_a_multisport_activity_completes_what_its_legs_do(self, committed_sessions, people, goal, read):
        goal(goal_distance=10000)
        goal(activity_type="bike", goal_distance=40000)
        with committed_sessions() as db:
            parent, legs = make_multisport(db, people.owner.id, start=_at(10), visibility=_Visibility.PUBLIC)
            db.commit()

        for viewer in ("owner", "follower"):
            assert read.feed(viewer) == {str(parent.id): [_WEEKLY_RUN, {**_WEEKLY_RUN, "activity_type": "bike"}]}
        assert read.one("owner", legs[-1].id) == [_WEEKLY_RUN]

    def test_a_period_that_ended_before_the_goal_was_made_is_left_out(self, goal, run, read):
        goal(created_at=_at(19), goal_distance=10000)
        week_before, same_week = run(_at(16)), run(_at(17))

        assert read.feed("owner") == {str(week_before.id): [], str(same_week.id): [_WEEKLY_RUN]}

    def test_the_day_a_goal_was_made_is_the_owners(self, committed_sessions, sign_in):
        with committed_sessions() as db:
            user = make_user(db, timezone="Asia/Tokyo", first_day_of_week="monday")
            # Monday the 17th in Tokyo, still Sunday the 16th in UTC.
            make_goal(db, user.id, created_at=_at(16, 20), goal_distance=10000)
            activity = make_activity(db, user.id, start_time=_at(16, 3), timezone="Asia/Tokyo")
            db.commit()

        response = sign_in(user).client.get(f"{_ACTIVITIES}/{activity.id}")

        assert response.json()["completed_goals"] == []


class TestAfterAChange:
    def test_deleting_the_activity_hands_the_goal_to_the_next_one(self, goal, run, read):
        goal()
        first, reaching, after = run(_at(10)), run(_at(12)), run(_at(14))
        assert read.one("owner", reaching.id) == [_WEEKLY_RUN]

        for viewer in ("owner", "follower"):
            assert read.feed(viewer)[str(after.id)] == []
        response = read.client("owner").delete(f"{_ACTIVITIES}/{reaching.id}", headers={"If-Match": '"1"'})
        assert response.status_code == 204, response.text

        for viewer in ("owner", "follower"):
            assert read.feed(viewer) == {str(first.id): [], str(after.id): [_WEEKLY_RUN]}

    def test_deleting_an_earlier_activity_can_leave_the_goal_uncompleted(self, goal, run, read):
        goal()
        first, reaching = run(_at(10)), run(_at(12))

        read.client("owner").delete(f"{_ACTIVITIES}/{first.id}", headers={"If-Match": '"1"'})

        assert read.feed("owner") == {str(reaching.id): []}

    def test_hiding_an_activity_takes_it_out_and_the_edit_answers_with_it(self, goal, run, read):
        goal(goal_distance=10000)
        activity, after = run(_at(10)), run(_at(12))

        response = read.client("owner").patch(
            f"{_ACTIVITIES}/{activity.id}", json={"is_hidden": True}, headers={"If-Match": '"1"'}
        )

        assert response.status_code == 200, response.text
        assert response.json()["completed_goals"] == []
        assert read.one("owner", after.id) == [_WEEKLY_RUN]

    def test_a_late_arrival_moves_the_completion(self, goal, run, read):
        goal()
        first, second = run(_at(11)), run(_at(12))
        assert read.one("owner", second.id) == [_WEEKLY_RUN]

        run(_at(10))

        assert (read.one("owner", first.id), read.one("owner", second.id)) == ([_WEEKLY_RUN], [])


class TestAnotherViewer:
    def test_a_viewer_sees_the_goal_when_the_owner_shares_them(self, goal, run, read):
        goal(goal_distance=10000)
        activity = run(_at(10))

        for viewer in ("follower", "stranger"):
            assert read.one(viewer, activity.id) == [_WEEKLY_RUN]

    def test_goals_are_shared_by_nobody_until_they_choose_to(self, committed_sessions, sign_in):
        with committed_sessions() as db:
            owner, viewer = make_user(db, timezone="UTC"), make_user(db, timezone="UTC")
            make_goal(db, owner.id, created_at=_LONG_AGO, goal_distance=10000)
            activity = make_activity(db, owner.id, visibility=_Visibility.PUBLIC, start_time=_at(10))
            db.commit()

        def read_as(user):
            return sign_in(user).client.get(f"{_ACTIVITIES}/{activity.id}").json()["completed_goals"]

        assert (read_as(owner), read_as(viewer)) == ([_WEEKLY_RUN], [])

    @pytest.mark.parametrize(
        "withheld",
        [
            {"visibility": _Visibility.PRIVATE},
            {"hide_start_time": True},
            {"strava_activity_id": 77},
        ],
        ids=["private", "hidden start", "live strava"],
    )
    def test_an_activity_the_viewer_may_not_place_does_not_count_for_them(self, goal, run, read, withheld):
        goal()
        run(_at(10), **withheld)
        second, third = run(_at(12)), run(_at(14))

        assert (read.one("owner", second.id), read.one("owner", third.id)) == ([_WEEKLY_RUN], [])
        assert (read.one("follower", second.id), read.one("follower", third.id)) == ([], [_WEEKLY_RUN])

    def test_an_activity_for_followers_counts_for_a_follower_only(self, goal, run, read):
        goal()
        run(_at(10), visibility=_Visibility.FOLLOWERS)
        second = run(_at(12))

        assert (read.one("follower", second.id), read.one("stranger", second.id)) == ([_WEEKLY_RUN], [])

    @pytest.mark.parametrize(
        ("goal_type", "target", "fields", "flag"),
        [
            ("calories", {"goal_calories": 500}, {"calories": 500}, "hide_calories"),
            ("elevation", {"goal_elevation": 300}, {"elevation_gain": 300}, "hide_elevation"),
        ],
    )
    def test_a_hidden_metric_completes_no_goal_of_it(self, goal, run, read, goal_type, target, fields, flag):
        goal(goal_type=goal_type, **{"goal_distance": None, **target})
        activity = run(_at(10), **fields, **{flag: True})

        assert read.one("owner", activity.id) == [{**_WEEKLY_RUN, "goal_type": goal_type}]
        assert read.one("follower", activity.id) == []

    def test_the_answer_never_holds_the_target_or_the_total(self, goal, run, read):
        goal(goal_distance=10000)
        activity = run(_at(10))

        [completed] = read.one("follower", activity.id)

        assert set(completed) == {"interval", "activity_type", "goal_type"}

    def test_owners_on_one_feed_are_measured_apart(self, committed_sessions, people, goal, run, read):
        goal()
        first = run(_at(10))
        with committed_sessions() as db:
            other = make_user(db, timezone="UTC", first_day_of_week="monday")
            make_follow(db, people.follower.id, other.id, accepted=True)
            _share_goals(db, other.id)
            make_goal(db, other.id, created_at=_LONG_AGO, goal_distance=10000)
            theirs = make_activity(db, other.id, visibility=_Visibility.PUBLIC, start_time=_at(12))
            db.commit()

        assert read.feed("follower") == {str(first.id): [], str(theirs.id): [_WEEKLY_RUN]}


class TestReads:
    def test_a_signed_in_detail_carries_them_and_a_public_link_does_not(self, goal, run, read, client):
        goal(goal_distance=10000)
        activity = run(_at(10))

        detail = read.client("follower").get(f"{_ACTIVITIES}/{activity.id}/detail").json()
        public = client.get(f"{core_config.ROOT_PATH}/public/activities/{activity.id}")

        assert detail["activity"]["completed_goals"] == [_WEEKLY_RUN]
        assert public.status_code != 200 or public.json().get("completed_goals", []) == []

    def test_a_detail_limit_leaves_the_goals_open(self, committed_sessions, people, goal, run, read):
        goal(goal_distance=10000)
        activity = run(_at(10))
        limit_account(committed_sessions, people.owner.id, activity_detail_days=1)

        assert read.one("follower", activity.id) == [_WEEKLY_RUN]

    def test_no_activities_and_no_goals_have_no_entries(self, db):
        user = make_user(db)
        activity = make_activity(db, user.id)

        assert goals_integration.completed_goals_for_activities([], user.id, db) == {}
        assert goals_integration.completed_goals_for_activities([activity], user.id, db) == {}

    def test_the_number_of_queries_does_not_grow_with_the_activities(self, db):
        user = make_user(db, timezone="UTC")
        for interval in ("daily", "weekly"):
            make_goal(db, user.id, created_at=_LONG_AGO, interval=interval, goal_distance=10000)
        activities = [make_activity(db, user.id, start_time=_at(day)) for day in range(3, 23)]
        statements: list[str] = []

        def count(*args: object) -> None:
            statements.append(str(args[2]))

        def queries(read_activities) -> int:
            statements.clear()
            assert goals_integration.completed_goals_for_activities(read_activities, user.id, db)
            return len(statements)

        event.listen(db.get_bind(), "before_cursor_execute", count)
        try:
            assert queries(activities) == queries(activities[:1])
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", count)
