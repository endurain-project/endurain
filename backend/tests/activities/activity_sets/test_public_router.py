"""The public workout sets route, through the production application: it follows the parent activity's visibility."""

import uuid

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
from tests._factories.activities import DEFAULT_START, make_sets

_VISIBILITY = activity_constants.ActivityVisibility


def _url(activity_id: uuid.UUID | str) -> str:
    return f"{core_config.ROOT_PATH}/public/activities/{activity_id}/sets"


def _stage(db, activity):
    make_sets(
        db,
        activity,
        [{"start_time": DEFAULT_START.isoformat(), "duration": 30.0, "set_type": "active", "weight": 20.0}],
    )


@pytest.mark.usefixtures("public_links")
class TestPublicList:
    def test_the_sets_of_a_public_activity_need_no_credentials_and_follow_its_flags(self, client, make_owned_activity):
        activity = make_owned_activity(_VISIBILITY.PUBLIC, stage=_stage, hide_start_time=True)

        response = client.get(_url(activity.id))

        assert response.status_code == 200
        [item] = response.json()["items"]
        assert (item["weight"], item["start_time"]) == (20.0, None)

    @pytest.mark.parametrize("visibility", [_VISIBILITY.FOLLOWERS, _VISIBILITY.PRIVATE])
    def test_an_activity_that_is_not_public_answers_as_a_missing_one_does(
        self, client, make_owned_activity, visibility
    ):
        activity = make_owned_activity(visibility, stage=_stage)

        refused = client.get(_url(activity.id))
        missing = client.get(_url(uuid.uuid4()))

        assert refused.status_code == missing.status_code == 404
        assert (refused.json()["type"], refused.json()["detail"]) == (missing.json()["type"], missing.json()["detail"])

    def test_hide_workout_sets_steps_serves_nothing(self, client, make_owned_activity):
        activity = make_owned_activity(_VISIBILITY.PUBLIC, stage=_stage, hide_workout_sets_steps=True)

        assert client.get(_url(activity.id)).json()["total"] == 0

    def test_a_malformed_activity_id_is_a_validation_error(self, client):
        assert client.get(_url("not-a-uuid")).status_code == 422


def test_with_public_links_off_a_public_activity_is_not_found(client, make_owned_activity):
    activity = make_owned_activity(_VISIBILITY.PUBLIC, stage=_stage)

    assert client.get(_url(activity.id)).status_code == 404
