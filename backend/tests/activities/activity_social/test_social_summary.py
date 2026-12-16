"""The likes and comment summary on the feed, the activity lists, the signed-in reads and an edit, and nowhere else."""

from datetime import UTC, datetime

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
from tests._factories.activities import make_activity, make_comment, make_like
from tests._factories.server_settings import edit_server_settings
from tests._factories.sync import restamp

_ROOT = core_config.ROOT_PATH
_VISIBILITY = activity_constants.ActivityVisibility


@pytest.fixture
def given(committed_sessions, people):
    """Commit likes by the follower and the stranger and two comments by the follower on an activity of the owner."""

    def give(activity):
        with committed_sessions() as db:
            mine = make_like(db, activity, people.follower.id)
            make_like(db, activity, people.stranger.id)
            make_comment(db, activity, people.follower.id)
            make_comment(db, activity, people.follower.id, "Again")
            db.commit()
        return mine

    return give


def _without_likers(social: dict) -> dict:
    """The summary without its faces, whose order within one transaction is the database's to pick."""
    return {key: value for key, value in social.items() if key != "recent_likers"}


def _item(body: dict, activity_id) -> dict:
    return next(item for item in body["items"] if item["id"] == str(activity_id))


class TestRecentLikers:
    def test_whoever_may_list_the_likers_sees_their_faces_and_nobody_else_does(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        given(activity)

        def faces(viewer) -> set[str]:
            body = sign_in(viewer).client.get(f"{_ROOT}/users/{people.owner.id}/activities").json()
            return {liker["id"] for liker in _item(body, activity.id)["social"]["recent_likers"]}

        assert faces(people.owner) == {str(people.follower.id), str(people.stranger.id)}
        assert faces(people.follower) == {str(people.follower.id), str(people.stranger.id)}
        assert faces(people.stranger) == set()

    def test_a_face_carries_the_public_profile_and_nothing_private(self, sign_in, people, make_owned_activity, given):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        given(activity)

        body = sign_in(people.owner).client.get(f"{_ROOT}/activities/feed", params={"scope": "mine"}).json()

        liker = _item(body, activity.id)["social"]["recent_likers"][0]
        assert set(liker) == {"id", "name", "username", "city", "photo_path"}


class TestFeed:
    def test_the_following_feed_carries_the_counts_and_only_the_viewers_own_like(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity(_VISIBILITY.FOLLOWERS)
        mine = given(activity)

        body = sign_in(people.follower).client.get(f"{_ROOT}/activities/feed").json()

        assert _without_likers(_item(body, activity.id)["social"]) == {
            "like_count": 2,
            "comment_count": 2,
            "viewer_like_id": str(mine.id),
            "is_like_list_visible": True,
        }

    def test_the_own_feed_carries_the_counts_and_lets_the_owner_list_the_likers(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity()
        given(activity)

        body = sign_in(people.owner).client.get(f"{_ROOT}/activities/feed", params={"scope": "mine"}).json()

        assert _without_likers(_item(body, activity.id)["social"]) == {
            "like_count": 2,
            "comment_count": 2,
            "viewer_like_id": None,
            "is_like_list_visible": True,
        }

    def test_an_activity_nobody_reacted_to_has_zero_counts(self, sign_in, people, make_owned_activity):
        activity = make_owned_activity()

        body = sign_in(people.owner).client.get(f"{_ROOT}/activities/feed", params={"scope": "mine"}).json()

        assert _without_likers(_item(body, activity.id)["social"]) == {
            "like_count": 0,
            "comment_count": 0,
            "viewer_like_id": None,
            "is_like_list_visible": True,
        }


class TestAnotherUsersList:
    def test_an_accepted_follower_reads_the_counts_and_may_list_the_likers(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity(_VISIBILITY.FOLLOWERS)
        mine = given(activity)

        body = sign_in(people.follower).client.get(f"{_ROOT}/users/{people.owner.id}/activities").json()

        assert _without_likers(_item(body, activity.id)["social"]) == {
            "like_count": 2,
            "comment_count": 2,
            "viewer_like_id": str(mine.id),
            "is_like_list_visible": True,
        }

    def test_a_stranger_reads_the_counts_of_a_public_activity_but_may_not_list_the_likers(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        given(activity)

        body = sign_in(people.stranger).client.get(f"{_ROOT}/users/{people.owner.id}/activities").json()

        social = _item(body, activity.id)["social"]
        assert (social["like_count"], social["comment_count"], social["is_like_list_visible"]) == (2, 2, False)
        assert social["viewer_like_id"] is not None

    def test_the_viewers_own_like_is_the_only_one_named(self, sign_in, people, make_owned_activity, given):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        mine = given(activity)

        body = sign_in(people.follower).client.get(f"{_ROOT}/users/{people.owner.id}/activities").json()

        assert _item(body, activity.id)["social"]["viewer_like_id"] == str(mine.id)

    def test_the_owner_reading_their_own_list_through_the_users_route_reads_the_counts(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity()
        given(activity)

        body = sign_in(people.owner).client.get(f"{_ROOT}/users/{people.owner.id}/activities").json()

        assert _without_likers(_item(body, activity.id)["social"]) == {
            "like_count": 2,
            "comment_count": 2,
            "viewer_like_id": None,
            "is_like_list_visible": True,
        }

    def test_the_own_list_carries_the_counts_and_lets_the_owner_list_the_likers(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity()
        given(activity)

        body = sign_in(people.owner).client.get(f"{_ROOT}/activities").json()

        assert _without_likers(_item(body, activity.id)["social"]) == {
            "like_count": 2,
            "comment_count": 2,
            "viewer_like_id": None,
            "is_like_list_visible": True,
        }


class TestDetail:
    def test_the_signed_in_detail_carries_the_summary_of_its_activity(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity(_VISIBILITY.FOLLOWERS)
        mine = given(activity)

        body = sign_in(people.follower).client.get(f"{_ROOT}/activities/{activity.id}/detail").json()

        assert _without_likers(body["activity"]["social"]) == {
            "like_count": 2,
            "comment_count": 2,
            "viewer_like_id": str(mine.id),
            "is_like_list_visible": True,
        }

    def test_a_leg_of_the_detail_carries_none(self, sign_in, people, committed_sessions):
        with committed_sessions() as db:
            parent = make_activity(db, people.owner.id)
            make_activity(db, people.owner.id, parent_activity_id=parent.id)
            db.commit()

        body = sign_in(people.owner).client.get(f"{_ROOT}/activities/{parent.id}/detail").json()

        assert body["legs"]["items"][0]["social"] is None

    def test_the_signed_in_activity_read_carries_the_summary_of_its_activity(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity(_VISIBILITY.FOLLOWERS)
        mine = given(activity)

        body = sign_in(people.follower).client.get(f"{_ROOT}/activities/{activity.id}").json()

        assert _without_likers(body["social"]) == {
            "like_count": 2,
            "comment_count": 2,
            "viewer_like_id": str(mine.id),
            "is_like_list_visible": True,
        }

    def test_an_edit_answers_with_the_summary_of_its_activity(self, sign_in, people, make_owned_activity, given):
        activity = make_owned_activity(_VISIBILITY.FOLLOWERS)
        given(activity)

        response = sign_in(people.owner).client.patch(
            f"{_ROOT}/activities/{activity.id}",
            json={"name": "Renamed"},
            headers={"If-Match": f'"{activity.version}"'},
        )

        assert response.status_code == 200
        assert _without_likers(response.json()["social"]) == {
            "like_count": 2,
            "comment_count": 2,
            "viewer_like_id": None,
            "is_like_list_visible": True,
        }

    def test_the_activity_read_of_a_leg_carries_none(self, sign_in, people, committed_sessions):
        with committed_sessions() as db:
            parent = make_activity(db, people.owner.id)
            leg = make_activity(db, people.owner.id, parent_activity_id=parent.id)
            db.commit()

        body = sign_in(people.owner).client.get(f"{_ROOT}/activities/{leg.id}").json()

        assert body["social"] is None


class TestNoSummaryElsewhere:
    @pytest.fixture
    def reacted(self, people, make_owned_activity, given):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        given(activity)
        return activity

    def test_the_sync_carries_none(self, sign_in, people, reacted, committed_sessions):
        with committed_sessions() as db:
            restamp(db, activity_models.Activity, [reacted.id], datetime(2026, 1, 1, tzinfo=UTC))
            db.commit()

        body = sign_in(people.owner).client.get(f"{_ROOT}/sync").json()

        records = [change["record"] for change in body["changes"] if change["id"] == str(reacted.id)]
        assert len(records) == 1
        assert records[0]["social"] is None

    def test_public_links_show_no_like_or_comments(self, client, people, reacted, committed_sessions):
        with committed_sessions() as db:
            edit_server_settings(db, public_shareable_links=True)
            db.commit()

        read = client.get(f"{_ROOT}/public/activities/{reacted.id}")
        detail = client.get(f"{_ROOT}/public/activities/{reacted.id}/detail")

        assert read.status_code == detail.status_code == 200
        assert read.json()["social"] is None
        assert detail.json()["activity"]["social"] is None
