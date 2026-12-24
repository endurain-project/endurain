"""The public workout steps route, through the production application: it follows the parent's visibility."""

import uuid

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
from tests._factories.activities import DEFAULT_START, make_workout_steps

_VISIBILITY = activity_constants.ActivityVisibility


def _url(activity_id: uuid.UUID | str) -> str:
    return f"{core_config.ROOT_PATH}/public/activities/{activity_id}/workout-steps"


def _stage(db, activity):
    make_workout_steps(db, activity, [{"message_index": 0, "duration_type": "time", "notes": "go"}])


def _named_stage(db, activity):
    make_workout_steps(
        db,
        activity,
        [{"message_index": 0, "exercise_category": 28, "exercise_name": 61, "name": "Heavy day with Bob"}],
    )


def _heart_rate_stage(db, activity):
    make_workout_steps(
        db,
        activity,
        [
            {
                "message_index": 0,
                "duration_type": "time",
                "duration_value": 300.0,
                "target_type": "heart_rate",
                "target_value": 4,
            },
            {"message_index": 1, "duration_type": "hr_greater_than", "duration_value": 250.0},
        ],
    )


@pytest.mark.usefixtures("public_links")
class TestPublicList:
    def test_the_steps_of_a_public_activity_need_no_credentials(self, client, make_owned_activity):
        activity = make_owned_activity(_VISIBILITY.PUBLIC, stage=_stage)

        response = client.get(_url(activity.id))

        assert response.status_code == 200
        assert [item["notes"] for item in response.json()["items"]] == ["go"]

    def test_a_step_is_served_with_its_name_and_the_keys_of_its_codes(self, client, make_owned_activity):
        activity = make_owned_activity(_VISIBILITY.PUBLIC, stage=_named_stage)

        [item] = client.get(_url(activity.id)).json()["items"]

        assert (item["name"], item["exercise_category_key"], item["exercise_name_key"]) == (
            "Heavy day with Bob",
            "squat",
            "squat",
        )

    def test_the_name_of_a_step_is_never_served_when_the_steps_are_hidden_or_the_activity_is_not_public(
        self, client, make_owned_activity
    ):
        hidden = make_owned_activity(_VISIBILITY.PUBLIC, stage=_named_stage, hide_workout_sets_steps=True)
        private = make_owned_activity(
            _VISIBILITY.PRIVATE,
            stage=_named_stage,
            start_time=DEFAULT_START.replace(day=12),
            end_time=DEFAULT_START.replace(day=12, hour=9),
        )

        for activity in (hidden, private):
            assert "Heavy day with Bob" not in client.get(_url(activity.id)).text

    def test_the_heart_rate_of_a_step_is_withheld_when_the_activity_hides_it(self, client, make_owned_activity):
        activity = make_owned_activity(_VISIBILITY.PUBLIC, stage=_heart_rate_stage, hide_hr=True)

        steps = client.get(_url(activity.id)).json()["items"]
        detail = client.get(f"{core_config.ROOT_PATH}/public/activities/{activity.id}/detail").json()

        assert [(step["target_value"], step["duration_value"]) for step in steps] == [(None, 300.0), (None, None)]
        assert detail["workout_steps"]["items"] == steps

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
