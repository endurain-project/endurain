"""The public photo list, through the production application: it follows the activity's visibility and its flags."""

import uuid

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
from tests._factories.activities import DEFAULT_START, make_stored_media
from tests._helpers import images

_VISIBILITY = activity_constants.ActivityVisibility
_PHOTO = images.jpeg_taken(
    latitude=("N", (38.0, 42.0, 0.0)), longitude=("W", (9.0, 8.0, 0.0)), taken="2025:03:10 08:30:00", offset="+00:00"
)


def _url(activity_id: uuid.UUID | str) -> str:
    return f"{core_config.ROOT_PATH}/public/activities/{activity_id}/media"


def _stage(db, activity):
    make_stored_media(db, activity, _PHOTO, "a.jpg")


@pytest.mark.usefixtures("public_links")
class TestPublicList:
    def test_the_photos_of_a_public_activity_need_no_credentials_and_their_urls_serve_them(
        self, client, make_owned_activity
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC, stage=_stage)

        response = client.get(_url(activity.id))

        assert response.status_code == 200
        [photo] = response.json()["items"]
        assert (photo["latitude"], photo["taken_at"]) == (pytest.approx(38.7), "2025-03-10T08:30:00Z")
        assert client.get(photo["url"]).headers["content-type"] == "image/jpeg"

    def test_what_the_activity_hides_is_left_out_of_its_photos(self, client, make_owned_activity):
        activity = make_owned_activity(_VISIBILITY.PUBLIC, stage=_stage, hide_map=True, hide_start_time=True)

        [photo] = client.get(_url(activity.id)).json()["items"]

        assert (photo["latitude"], photo["longitude"], photo["taken_at"]) == (None, None, None)

    @pytest.mark.parametrize("visibility", [_VISIBILITY.FOLLOWERS, _VISIBILITY.PRIVATE])
    def test_an_activity_that_is_not_public_answers_as_a_missing_one_does(
        self, client, make_owned_activity, visibility
    ):
        activity = make_owned_activity(visibility, stage=_stage)

        refused = client.get(_url(activity.id))
        missing = client.get(_url(uuid.uuid4()))

        assert refused.status_code == missing.status_code == 404
        assert (refused.json()["type"], refused.json()["detail"]) == (missing.json()["type"], missing.json()["detail"])

    def test_hidden_photos_are_an_empty_page_and_a_hidden_activity_is_not_found(self, client, make_owned_activity):
        no_photos = make_owned_activity(_VISIBILITY.PUBLIC, stage=_stage, hide_photos=True)
        hidden = make_owned_activity(
            _VISIBILITY.PUBLIC,
            stage=_stage,
            is_hidden=True,
            start_time=DEFAULT_START.replace(day=11),
            end_time=DEFAULT_START.replace(day=11, hour=9),
        )

        assert client.get(_url(no_photos.id)).json()["total"] == 0
        assert client.get(_url(hidden.id)).status_code == 404

    def test_the_public_detail_carries_the_same_photos(self, client, make_owned_activity):
        activity = make_owned_activity(_VISIBILITY.PUBLIC, stage=_stage)

        detail = client.get(f"{core_config.ROOT_PATH}/public/activities/{activity.id}/detail").json()

        [photo] = client.get(_url(activity.id)).json()["items"]
        assert [item["id"] for item in detail["activity"]["media"]] == [photo["id"]]

    def test_a_malformed_activity_id_is_a_validation_error(self, client):
        assert client.get(_url("not-a-uuid")).status_code == 422


def test_with_public_links_off_the_photos_of_a_public_activity_are_not_found(client, make_owned_activity):
    activity = make_owned_activity(_VISIBILITY.PUBLIC, stage=_stage)

    assert client.get(_url(activity.id)).status_code == 404
