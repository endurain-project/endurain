"""The kudos and comment summary on the feed, another user's list and the signed-in detail, and nowhere else."""

from datetime import UTC, datetime

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
from tests._factories.activities import make_activity, make_comment, make_kudos
from tests._factories.server_settings import edit_server_settings
from tests._factories.sync import restamp

_ROOT = core_config.ROOT_PATH
_VISIBILITY = activity_constants.ActivityVisibility


@pytest.fixture
def given(committed_sessions, people):
    """Commit kudos by the follower and the stranger and two comments by the follower on an activity of the owner."""

    def give(activity):
        with committed_sessions() as db:
            mine = make_kudos(db, activity, people.follower.id)
            make_kudos(db, activity, people.stranger.id)
            make_comment(db, activity, people.follower.id)
            make_comment(db, activity, people.follower.id, "Again")
            db.commit()
        return mine

    return give


def _item(body: dict, activity_id) -> dict:
    return next(item for item in body["items"] if item["id"] == str(activity_id))


class TestFeed:
    def test_the_following_feed_carries_the_counts_and_only_the_viewers_own_kudos(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity(_VISIBILITY.FOLLOWERS)
        mine = given(activity)

        body = sign_in(people.follower).client.get(f"{_ROOT}/activities/feed").json()

        assert _item(body, activity.id)["social"] == {
            "kudos_count": 2,
            "comment_count": 2,
            "viewer_kudos_id": str(mine.id),
            "is_kudos_list_visible": True,
        }

    def test_the_own_feed_carries_the_counts_and_lets_the_owner_list_the_givers(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity()
        given(activity)

        body = sign_in(people.owner).client.get(f"{_ROOT}/activities/feed", params={"scope": "mine"}).json()

        assert _item(body, activity.id)["social"] == {
            "kudos_count": 2,
            "comment_count": 2,
            "viewer_kudos_id": None,
            "is_kudos_list_visible": True,
        }

    def test_an_activity_nobody_reacted_to_has_zero_counts(self, sign_in, people, make_owned_activity):
        activity = make_owned_activity()

        body = sign_in(people.owner).client.get(f"{_ROOT}/activities/feed", params={"scope": "mine"}).json()

        assert _item(body, activity.id)["social"] == {
            "kudos_count": 0,
            "comment_count": 0,
            "viewer_kudos_id": None,
            "is_kudos_list_visible": True,
        }


class TestAnotherUsersList:
    def test_an_accepted_follower_reads_the_counts_and_may_list_the_givers(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity(_VISIBILITY.FOLLOWERS)
        mine = given(activity)

        body = sign_in(people.follower).client.get(f"{_ROOT}/users/{people.owner.id}/activities").json()

        assert _item(body, activity.id)["social"] == {
            "kudos_count": 2,
            "comment_count": 2,
            "viewer_kudos_id": str(mine.id),
            "is_kudos_list_visible": True,
        }

    def test_a_stranger_reads_the_counts_of_a_public_activity_but_may_not_list_the_givers(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        given(activity)

        body = sign_in(people.stranger).client.get(f"{_ROOT}/users/{people.owner.id}/activities").json()

        social = _item(body, activity.id)["social"]
        assert (social["kudos_count"], social["comment_count"], social["is_kudos_list_visible"]) == (2, 2, False)
        assert social["viewer_kudos_id"] is not None

    def test_the_viewers_own_kudos_is_the_only_one_named(self, sign_in, people, make_owned_activity, given):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        mine = given(activity)

        body = sign_in(people.follower).client.get(f"{_ROOT}/users/{people.owner.id}/activities").json()

        assert _item(body, activity.id)["social"]["viewer_kudos_id"] == str(mine.id)

    def test_the_owner_reading_their_own_list_through_the_users_route_reads_the_counts(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity()
        given(activity)

        body = sign_in(people.owner).client.get(f"{_ROOT}/users/{people.owner.id}/activities").json()

        assert _item(body, activity.id)["social"] == {
            "kudos_count": 2,
            "comment_count": 2,
            "viewer_kudos_id": None,
            "is_kudos_list_visible": True,
        }


class TestDetail:
    def test_the_signed_in_detail_carries_the_summary_of_its_activity(
        self, sign_in, people, make_owned_activity, given
    ):
        activity = make_owned_activity(_VISIBILITY.FOLLOWERS)
        mine = given(activity)

        body = sign_in(people.follower).client.get(f"{_ROOT}/activities/{activity.id}/detail").json()

        assert body["activity"]["social"] == {
            "kudos_count": 2,
            "comment_count": 2,
            "viewer_kudos_id": str(mine.id),
            "is_kudos_list_visible": True,
        }

    def test_a_leg_of_the_detail_carries_none(self, sign_in, people, committed_sessions):
        with committed_sessions() as db:
            parent = make_activity(db, people.owner.id)
            make_activity(db, people.owner.id, parent_activity_id=parent.id)
            db.commit()

        body = sign_in(people.owner).client.get(f"{_ROOT}/activities/{parent.id}/detail").json()

        assert body["legs"]["items"][0]["social"] is None


class TestNoSummaryElsewhere:
    @pytest.fixture
    def reacted(self, people, make_owned_activity, given):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        given(activity)
        return activity

    def test_the_activity_read_and_the_own_list_carry_none(self, sign_in, people, reacted):
        client = sign_in(people.owner).client

        read = client.get(f"{_ROOT}/activities/{reacted.id}").json()
        listed = client.get(f"{_ROOT}/activities").json()

        assert read["social"] is None
        assert _item(listed, reacted.id)["social"] is None

    def test_the_sync_carries_none(self, sign_in, people, reacted, committed_sessions):
        with committed_sessions() as db:
            restamp(db, activity_models.Activity, [reacted.id], datetime(2026, 1, 1, tzinfo=UTC))
            db.commit()

        body = sign_in(people.owner).client.get(f"{_ROOT}/sync").json()

        records = [change["record"] for change in body["changes"] if change["id"] == str(reacted.id)]
        assert len(records) == 1
        assert records[0]["social"] is None

    def test_public_links_show_no_kudos_or_comments(self, client, people, reacted, committed_sessions):
        with committed_sessions() as db:
            edit_server_settings(db, public_shareable_links=True)
            db.commit()

        read = client.get(f"{_ROOT}/public/activities/{reacted.id}")
        detail = client.get(f"{_ROOT}/public/activities/{reacted.id}/detail")

        assert read.status_code == detail.status_code == 200
        assert read.json()["social"] is None
        assert detail.json()["activity"]["social"] is None
