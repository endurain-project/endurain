"""The climbs of an activity: how they are read back, what each viewer gets and what the profile export carries."""

from datetime import timedelta

import pytest

import core.config as core_config
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_climbs.crud as climbs_crud
import modules.activities.activity_climbs.service as climbs_service
from modules.activities.activity_climbs.constants import ClimbGradeScale
from tests._factories.activities import DEFAULT_START, make_activity, make_climbs
from tests._factories.followers import make_follow
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user

_VISIBILITY = activity_constants.ActivityVisibility
_CLIMB = {
    "start_time": DEFAULT_START,
    "duration": 42.5,
    "grade_scale": ClimbGradeScale.VERMIN,
    "grade_code": 6,
    "completed": True,
    "sent": False,
    "falls": 1,
}


@pytest.fixture
def owner(db):
    return make_user(db)


@pytest.fixture
def follower(db, owner):
    user = make_user(db)
    make_follow(db, user.id, owner.id, accepted=True)
    return user


def _shared(db, owner, visibility=_VISIBILITY.FOLLOWERS, **flags):
    activity = make_activity(db, owner.id, visibility=visibility, **flags)
    make_climbs(db, activity, [_CLIMB])
    return activity


class TestRead:
    def test_a_climb_is_read_with_its_grade_named_and_ranked(self, db, owner):
        activity = make_activity(db, owner.id)

        [climb] = make_climbs(db, activity, [_CLIMB])

        assert (climb.start_time, climb.duration) == (DEFAULT_START, 42.5)
        assert (climb.grade_scale, climb.grade, climb.grade_rank) == (ClimbGradeScale.VERMIN, "V5", 6)
        assert (climb.completed, climb.sent, climb.falls) == (True, False, 1)

    def test_a_climb_with_nothing_but_a_start_reads_as_unknown(self, db, owner):
        [climb] = make_climbs(db, make_activity(db, owner.id), [{"start_time": DEFAULT_START}])

        values = climb.model_dump(exclude={"id", "activity_id", "start_time"})
        assert set(values.values()) == {None}

    def test_climbs_come_in_start_order_a_page_at_a_time(self, db, owner):
        activity = make_activity(db, owner.id)
        make_climbs(db, activity, [{"start_time": DEFAULT_START + timedelta(minutes=m)} for m in (20, 0, 10)])
        make_climbs(db, make_activity(db, make_user(db).id), [_CLIMB])

        first = climbs_service.list_activity_climbs(activity.id, owner.id, db, page_number=1, num_records=2)
        last = climbs_service.list_activity_climbs(activity.id, owner.id, db, page_number=2, num_records=2)

        starts = [climb.start_time for climb in [*first.items, *last.items]]
        assert starts == [DEFAULT_START + timedelta(minutes=m) for m in (0, 10, 20)]
        assert (first.total, first.next, last.next) == (3, 2, None)

    def test_the_profile_export_carries_the_codes_and_not_the_name(self, db, owner):
        activity = _shared(db, owner)

        [exported] = climbs_crud.get_activities_climbs([activity.id], db)

        values = exported.model_dump(mode="json")
        assert (values["grade_scale"], values["grade_code"]) == ("vermin", 6)
        assert not {"grade", "grade_rank"} & values.keys()
        assert climbs_crud.get_activities_climbs([], db) == []


class TestViewers:
    def test_the_owner_reads_the_climbs_whole_whatever_the_flags_say(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PRIVATE, hide_start_time=True, hide_workout_sets_steps=True)

        [climb] = climbs_service.list_activity_climbs(activity.id, owner.id, db).items

        assert (climb.start_time, climb.grade) == (DEFAULT_START, "V5")

    def test_hide_start_time_clears_only_the_start_for_a_follower(self, db, owner, follower):
        activity = _shared(db, owner, hide_start_time=True)

        [climb] = climbs_service.list_activity_climbs(activity.id, follower.id, db).items

        assert (climb.start_time, climb.grade, climb.duration) == (None, "V5", 42.5)

    def test_hide_workout_sets_steps_gives_a_follower_no_climbs(self, db, owner, follower):
        activity = _shared(db, owner, hide_workout_sets_steps=True)

        page = climbs_service.list_activity_climbs(activity.id, follower.id, db)

        assert (page.items, page.total) == ([], 0)

    def test_a_stranger_gets_not_found(self, db, owner):
        activity = _shared(db, owner)

        with pytest.raises(core_exceptions.NotFoundError):
            climbs_service.list_activity_climbs(activity.id, make_user(db).id, db)

    def test_a_public_link_serves_a_public_activity_only(self, db, owner):
        edit_server_settings(db, public_shareable_links=True)
        public = _shared(db, owner, _VISIBILITY.PUBLIC, hide_start_time=True)
        followers = _shared(
            db, owner, start_time=DEFAULT_START.replace(day=12), end_time=DEFAULT_START.replace(day=12, hour=9)
        )

        [climb] = climbs_service.list_public_activity_climbs(public.id, db).items

        assert (climb.start_time, climb.grade) == (None, "V5")
        with pytest.raises(core_exceptions.NotFoundError):
            climbs_service.list_public_activity_climbs(followers.id, db)


class TestRoutes:
    @pytest.fixture
    def stored(self, committed_sessions):
        with committed_sessions() as db:
            edit_server_settings(db, public_shareable_links=True)
            author = make_user(db, timezone="UTC")
            activity = _shared(db, author, _VISIBILITY.PUBLIC)
            db.commit()
        return author, activity

    @pytest.mark.parametrize("prefix", ["", "/public"], ids=["signed in", "public"])
    def test_a_page_of_climbs_is_served(self, sign_in, client, stored, prefix):
        author, activity = stored
        reader = client if prefix else sign_in(author).client

        response = reader.get(f"{core_config.ROOT_PATH}{prefix}/activities/{activity.id}/climbs")

        assert response.status_code == 200
        body = response.json()
        assert (body["total"], body["page"], body["next"], body["detail_locked"]) == (1, 1, None, False)
        [climb] = body["items"]
        assert climb.pop("id")
        assert climb == {
            "activity_id": str(activity.id),
            "start_time": "2025-03-10T08:00:00Z",
            "duration": 42.5,
            "grade_scale": "vermin",
            "grade": "V5",
            "grade_rank": 6,
            "completed": True,
            "sent": False,
            "falls": 1,
        }
