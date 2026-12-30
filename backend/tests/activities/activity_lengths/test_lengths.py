"""The pool lengths of a lap swim: how they are read back and what each viewer gets."""

import pytest

import core.config as core_config
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_lengths.crud as lengths_crud
import modules.activities.activity_lengths.service as lengths_service
from tests._factories.activities import make_activity, make_lengths
from tests._factories.followers import make_follow
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user

_VISIBILITY = activity_constants.ActivityVisibility
_LENGTH = {"number": 1, "lap_number": 1, "duration": 25.5, "strokes": 14, "swim_stroke": "breaststroke"}


@pytest.fixture
def owner(db):
    return make_user(db)


@pytest.fixture
def follower(db, owner):
    user = make_user(db)
    make_follow(db, user.id, owner.id, accepted=True)
    return user


def _shared(db, owner, visibility=_VISIBILITY.FOLLOWERS, **flags):
    activity = make_activity(
        db, owner.id, activity_type=activity_constants.ActivityType.LAP_SWIMMING, visibility=visibility, **flags
    )
    make_lengths(db, activity, [_LENGTH])
    return activity


def _values(length):
    return length.model_dump(mode="json", exclude={"id", "activity_id"})


class TestRead:
    def test_a_length_is_read_as_stored(self, db, owner):
        [length] = make_lengths(db, make_activity(db, owner.id), [_LENGTH])

        assert _values(length) == _LENGTH

    def test_a_length_with_nothing_but_its_number_reads_as_unknown(self, db, owner):
        [length] = make_lengths(db, make_activity(db, owner.id), [{"number": 1}])

        assert _values(length) == {**dict.fromkeys(_LENGTH), "number": 1}

    def test_lengths_come_in_the_order_swum_a_page_at_a_time(self, db, owner):
        activity = make_activity(db, owner.id)
        make_lengths(db, activity, [{"number": number} for number in (3, 1, 2)])
        make_lengths(db, make_activity(db, make_user(db).id), [_LENGTH])

        first = lengths_service.list_activity_lengths(activity.id, owner.id, db, page_number=1, num_records=2)
        last = lengths_service.list_activity_lengths(activity.id, owner.id, db, page_number=2, num_records=2)

        assert [length.number for length in [*first.items, *last.items]] == [1, 2, 3]
        assert (first.total, first.next, last.next) == (3, 2, None)

    def test_the_export_reads_the_lengths_of_the_activities_asked_for(self, db, owner):
        activity = _shared(db, owner)
        make_lengths(db, make_activity(db, make_user(db).id), [_LENGTH])

        [exported] = lengths_crud.get_activities_lengths([activity.id], db)

        assert (exported.activity_id, _values(exported)) == (activity.id, _LENGTH)
        assert lengths_crud.get_activities_lengths([], db) == []


class TestViewers:
    _FLAGS = ("hide_laps", "hide_cadence", "hide_pace", "hide_speed")

    def test_the_owner_reads_the_lengths_whole_whatever_the_flags_say(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PRIVATE, **dict.fromkeys(self._FLAGS, True))

        [length] = lengths_service.list_activity_lengths(activity.id, owner.id, db).items

        assert _values(length) == _LENGTH

    @pytest.mark.parametrize(
        ("flag", "withheld"),
        [("hide_cadence", "strokes"), ("hide_pace", "duration"), ("hide_speed", "duration")],
    )
    def test_a_flag_clears_only_what_it_hides_for_a_follower_and_a_public_link(
        self, db, owner, follower, flag, withheld
    ):
        edit_server_settings(db, public_shareable_links=True)
        activity = _shared(db, owner, _VISIBILITY.PUBLIC, **{flag: True})

        [followed] = lengths_service.list_activity_lengths(activity.id, follower.id, db).items
        [public] = lengths_service.list_public_activity_lengths(activity.id, db).items

        assert _values(followed) == _values(public) == {**_LENGTH, withheld: None}

    def test_hide_laps_gives_a_follower_no_lengths(self, db, owner, follower):
        page = lengths_service.list_activity_lengths(_shared(db, owner, hide_laps=True).id, follower.id, db)

        assert (page.items, page.total) == ([], 0)

    def test_a_stranger_and_a_public_link_to_a_followers_activity_get_not_found(self, db, owner):
        edit_server_settings(db, public_shareable_links=True)
        activity = _shared(db, owner)

        with pytest.raises(core_exceptions.NotFoundError):
            lengths_service.list_activity_lengths(activity.id, make_user(db).id, db)
        with pytest.raises(core_exceptions.NotFoundError):
            lengths_service.list_public_activity_lengths(activity.id, db)


class TestRoutes:
    @pytest.fixture
    def stored(self, committed_sessions):
        with committed_sessions() as db:
            edit_server_settings(db, public_shareable_links=True)
            author = make_user(db)
            activity = _shared(db, author, _VISIBILITY.PUBLIC)
            db.commit()
        return author, activity

    @pytest.mark.parametrize("prefix", ["", "/public"], ids=["signed in", "public"])
    def test_a_page_of_lengths_is_served(self, sign_in, client, stored, prefix):
        author, activity = stored
        reader = client if prefix else sign_in(author).client

        response = reader.get(f"{core_config.ROOT_PATH}{prefix}/activities/{activity.id}/lengths")

        assert response.status_code == 200
        body = response.json()
        assert (body["total"], body["page"], body["next"], body["detail_locked"]) == (1, 1, None, False)
        [length] = body["items"]
        assert length.pop("id")
        assert length == {"activity_id": str(activity.id), **_LENGTH}
