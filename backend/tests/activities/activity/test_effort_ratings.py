"""The athlete's own ratings of an activity: edited by the owner and seen by no one else."""

import jasil.runtime as jasil_runtime
import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.events as activity_events
import modules.activities.activity.models as activity_models
from tests._factories.activities import make_activity, make_multisport, make_source
from tests._factories.followers import make_follow
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user

_URL = f"{core_config.ROOT_PATH}/activities"
_USERS = f"{core_config.ROOT_PATH}/users"
_PUBLIC_URL = f"{core_config.ROOT_PATH}/public/activities"
_Visibility = activity_constants.ActivityVisibility
_FIELDS = ("workout_rpe", "workout_feeling")
_RATINGS = {"workout_rpe": 70, "workout_feeling": 80}


def _stored(committed_sessions, activity_id) -> activity_models.Activity:
    with committed_sessions() as db:
        row = db.get(activity_models.Activity, activity_id)
        db.expunge(row)
        return row


class TestEdit:
    def _patch(self, client, activity_id, body, *, version=1):
        return client.patch(f"{_URL}/{activity_id}", json=body, headers={"If-Match": f'"{version}"'})

    def test_both_ratings_are_set_and_then_cleared(self, me, owner, make_committed_activity, committed_sessions):
        activity = make_committed_activity(owner)

        set_ = self._patch(me.client, activity.id, _RATINGS)

        assert set_.status_code == 200
        assert (set_.json()["workout_rpe"], set_.json()["workout_feeling"]) == (70, 80)
        row = _stored(committed_sessions, activity.id)
        assert (row.workout_rpe, row.workout_feeling) == (70, 80)

        cleared = self._patch(me.client, activity.id, {"workout_rpe": None, "workout_feeling": None}, version=2)

        assert cleared.status_code == 200
        row = _stored(committed_sessions, activity.id)
        assert (row.workout_rpe, row.workout_feeling) == (None, None)

    @pytest.mark.parametrize(
        "body",
        [
            {"workout_rpe": 9},
            {"workout_rpe": 101},
            {"workout_feeling": -1},
            {"workout_feeling": 101},
            {"workout_feeling": 50.5},
        ],
    )
    def test_a_value_out_of_range_or_of_the_wrong_type_is_422(self, me, owner, make_committed_activity, body):
        activity = make_committed_activity(owner)

        assert self._patch(me.client, activity.id, body).status_code == 422

    def test_the_bounds_themselves_are_accepted(self, me, owner, make_committed_activity):
        activity = make_committed_activity(owner)

        response = self._patch(me.client, activity.id, {"workout_rpe": 10, "workout_feeling": 0})

        assert response.status_code == 200
        assert (response.json()["workout_rpe"], response.json()["workout_feeling"]) == (10, 0)

    def test_a_recorded_activity_takes_them_though_it_takes_no_measured_field(
        self, me, owner, arrange, committed_sessions
    ):
        activity = arrange(lambda db: make_activity(db, owner.id))
        arrange(lambda db: make_source(db, activity, kind="file", file_sha256="a" * 64, channel="upload"))

        assert self._patch(me.client, activity.id, {"distance": 5}).status_code == 409
        response = self._patch(me.client, activity.id, _RATINGS)

        assert response.status_code == 200
        assert _stored(committed_sessions, activity.id).workout_rpe == 70

    def test_a_leg_takes_them(self, me, owner, arrange, committed_sessions):
        _, legs = arrange(lambda db: make_multisport(db, owner.id))

        response = self._patch(me.client, legs[0].id, _RATINGS)

        assert response.status_code == 200
        assert _stored(committed_sessions, legs[0].id).workout_feeling == 80

    def test_an_edit_publishes_updated_naming_the_exertion(self, me, owner, make_committed_activity):
        activity = make_committed_activity(owner)
        delivered: list = []
        jasil_runtime.get_active_platform().events.subscribe(activity_events.ACTIVITY_UPDATED, delivered.append)

        self._patch(me.client, activity.id, {"workout_rpe": 60})

        [event] = delivered
        assert event.payload["changed_fields"] == ["workout_rpe"]


@pytest.fixture
def links_shared(arrange):
    arrange(lambda db: edit_server_settings(db, public_shareable_links=True))


@pytest.fixture
def viewer(arrange, owner):
    """A user who follows the owner, so the owner's activities reach them in the feed."""
    user = arrange(lambda db: make_user(db, timezone="UTC"))
    arrange(lambda db: make_follow(db, user.id, owner.id, accepted=True))
    return user


@pytest.fixture
def shared(arrange, owner):
    """A public multisport activity of the owner, each part holding both ratings."""
    return arrange(lambda db: make_multisport(db, owner.id, visibility=_Visibility.PUBLIC, **_RATINGS))


def _ratings(item) -> tuple:
    return tuple(item[field] for field in _FIELDS)


def _seen(paths: dict[str, object]) -> dict[str, list[tuple]]:
    """The ratings each path served, one tuple per activity it carried (a page, or a single activity)."""
    return {
        name: [_ratings(item) for item in (body if isinstance(body, list) else [body])] for name, body in paths.items()
    }


class TestOnlyTheOwnerSeesThem:
    def test_the_owner_reads_both_on_every_path(self, me, shared):
        parent, _ = shared
        seen = _seen(
            {
                "list": me.client.get(_URL).json()["items"],
                "feed": me.client.get(f"{_URL}/feed", params={"scope": "mine"}).json()["items"],
                "legs": me.client.get(f"{_URL}/{parent.id}/legs").json()["items"],
                "read": me.client.get(f"{_URL}/{parent.id}").json(),
                "detail": me.client.get(f"{_URL}/{parent.id}/detail").json()["activity"],
            }
        )

        assert all(ratings and set(ratings) == {(70, 80)} for ratings in seen.values()), seen

    def test_a_follower_gets_neither_from_the_list_the_feed_the_read_the_detail_and_the_legs(
        self, sign_in, viewer, owner, shared
    ):
        parent, _ = shared
        client = sign_in(viewer).client
        seen = _seen(
            {
                "user list": client.get(f"{_USERS}/{owner.id}/activities").json()["items"],
                "feed": client.get(f"{_URL}/feed").json()["items"],
                "legs": client.get(f"{_URL}/{parent.id}/legs").json()["items"],
                "read": client.get(f"{_URL}/{parent.id}").json(),
                "detail": client.get(f"{_URL}/{parent.id}/detail").json()["activity"],
            }
        )

        assert all(ratings and set(ratings) == {(None, None)} for ratings in seen.values()), seen

    def test_an_anonymous_viewer_gets_neither_from_the_shared_link_its_detail_and_its_legs(
        self, client, links_shared, shared
    ):
        parent, _ = shared
        seen = _seen(
            {
                "legs": client.get(f"{_PUBLIC_URL}/{parent.id}/legs").json()["items"],
                "read": client.get(f"{_PUBLIC_URL}/{parent.id}").json(),
                "detail": client.get(f"{_PUBLIC_URL}/{parent.id}/detail").json()["activity"],
            }
        )

        assert all(ratings and set(ratings) == {(None, None)} for ratings in seen.values()), seen
