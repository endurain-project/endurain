"""An activity the athlete enters by hand, through the real route and database."""

import uuid
from datetime import UTC, datetime, timedelta

import jasil.runtime as platform_runtime
import pytest
from sqlalchemy import func, select

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.activities.activity_calories.subscribers as calories_subscribers
import modules.auth.api_keys.constants as api_keys_constants
from tests._factories.activities import make_activity
from tests._factories.api_keys import key_client, make_api_key
from tests._factories.gears import make_gear
from tests._factories.health import make_health_weight
from tests._factories.ingestion import set_default_gear, set_privacy_defaults

_URL = f"{core_config.ROOT_PATH}/activities"
_START = datetime(2026, 3, 10, 7, 10, tzinfo=UTC)
_BODY = {
    "name": "Morning swim",
    "activity_type": "lap_swimming",
    "start_time": "2026-03-10T07:10:00Z",
    "timezone": "Europe/Lisbon",
    "duration_seconds": 1935,
    "distance": 1500,
}


@pytest.fixture
def me(make_signed_in):
    """A signed-in regular user."""
    return make_signed_in()


def _rows(sessions, user_id: uuid.UUID) -> list[activity_models.Activity]:
    with sessions() as db:
        return list(db.scalars(select(activity_models.Activity).where(activity_models.Activity.user_id == user_id)))


def _count(sessions, user_id: uuid.UUID) -> int:
    with sessions() as db:
        return (
            db.scalar(
                select(func.count())
                .select_from(activity_models.Activity)
                .where(activity_models.Activity.user_id == user_id)
            )
            or 0
        )


def _stored_gear_ids(user, activity_id: str) -> list[str]:
    return sorted(user.client.get(f"{_URL}/{activity_id}").json()["gear_ids"])


class TestCreate:
    def test_answers_201_with_its_location_etag_and_derived_values(self, me, committed_sessions):
        response = me.client.post(_URL, json=_BODY)

        assert response.status_code == 201, response.text
        body = response.json()
        assert response.headers["Location"].endswith(f"/activities/{body['id']}")
        assert response.headers["ETag"] == f'"{body["version"]}"'
        assert body["user_id"] == str(me.user.id)
        assert body["end_time"] == "2026-03-10T07:42:15Z"
        assert (body["total_elapsed_time"], body["total_timer_time"]) == (1935, 1935)
        assert body["average_speed"] == pytest.approx(1500 / 1935)
        assert body["pace"] == pytest.approx(1935 / 1500)
        assert body["timezone"] == "Europe/Lisbon"
        assert body["activity_type"] == "lap_swimming"
        assert [source["kind"] for source in body["sources"]] == ["manual"]
        assert body["social"] is not None
        assert _location_reads_back(me, response)

    def test_a_distance_of_zero_leaves_speed_and_pace_null(self, me):
        body = {key: value for key, value in _BODY.items() if key != "distance"}

        response = me.client.post(_URL, json={**body, "activity_type": "yoga"})

        assert response.status_code == 201, response.text
        assert (response.json()["distance"], response.json()["average_speed"], response.json()["pace"]) == (
            0,
            None,
            None,
        )

    def test_stores_what_the_athlete_entered(self, me, committed_sessions):
        response = me.client.post(
            _URL,
            json={
                **_BODY,
                "elevation_gain": 12,
                "workout_rpe": 60,
                "workout_feeling": 80,
                "description": "Easy lengths",
                "private_notes": "Left shoulder tight",
            },
        )

        assert response.status_code == 201, response.text
        [row] = _rows(committed_sessions, me.user.id)
        assert (row.elevation_gain, row.workout_rpe, row.workout_feeling) == (12, 60, 80)
        assert (row.description, row.private_notes) == ("Easy lengths", "Left shoulder tight")
        assert (row.name, row.timezone, row.start_time) == ("Morning swim", "Europe/Lisbon", _START)
        assert row.start_latitude is None


class TestPrivacy:
    def test_the_owners_defaults_are_applied(self, me, committed_sessions):
        with committed_sessions() as db:
            set_privacy_defaults(db, me.user.id, hide_activity_hr=True, default_activity_visibility="followers")
            db.commit()

        body = me.client.post(_URL, json=_BODY).json()

        assert body["hide_hr"] is True
        assert body["visibility"] == "followers"

    def test_a_given_visibility_wins(self, me, committed_sessions):
        with committed_sessions() as db:
            set_privacy_defaults(db, me.user.id, default_activity_visibility="public")
            db.commit()

        body = me.client.post(_URL, json={**_BODY, "visibility": "private"}).json()

        assert body["visibility"] == "private"


class TestGear:
    def test_the_default_gear_is_used_when_gear_ids_is_omitted(self, me, committed_sessions):
        with committed_sessions() as db:
            suit = make_gear(db, me.user.id, nickname="Suit", gear_type="wetsuit")
            set_default_gear(db, me.user.id, lap_swimming=[suit.id])
            db.commit()

        response = me.client.post(_URL, json=_BODY)

        assert _stored_gear_ids(me, response.json()["id"]) == [str(suit.id)]

    def test_a_given_empty_list_means_no_gear(self, me, committed_sessions):
        with committed_sessions() as db:
            suit = make_gear(db, me.user.id, nickname="Suit", gear_type="wetsuit")
            set_default_gear(db, me.user.id, lap_swimming=[suit.id])
            db.commit()

        response = me.client.post(_URL, json={**_BODY, "gear_ids": []})

        assert response.status_code == 201, response.text
        assert _stored_gear_ids(me, response.json()["id"]) == []

    def test_given_gear_is_stored(self, me, committed_sessions):
        with committed_sessions() as db:
            suit = make_gear(db, me.user.id, nickname="Suit", gear_type="wetsuit")
            db.commit()

        response = me.client.post(_URL, json={**_BODY, "gear_ids": [str(suit.id)]})

        assert response.status_code == 201, response.text
        assert _stored_gear_ids(me, response.json()["id"]) == [str(suit.id)]

    def test_another_users_gear_is_refused_and_nothing_is_stored(self, me, make_signed_in, committed_sessions):
        other = make_signed_in()
        with committed_sessions() as db:
            theirs = make_gear(db, other.user.id, nickname="Theirs", gear_type="wetsuit")
            db.commit()

        response = me.client.post(_URL, json={**_BODY, "gear_ids": [str(theirs.id)]})

        assert response.status_code == 404
        assert _count(committed_sessions, me.user.id) == 0

    def test_gear_that_does_not_fit_the_sport_is_refused(self, me, committed_sessions):
        with committed_sessions() as db:
            bike = make_gear(db, me.user.id, nickname="Bike", gear_type="bike")
            db.commit()

        response = me.client.post(_URL, json={**_BODY, "gear_ids": [str(bike.id)]})

        assert response.status_code == 400
        assert _count(committed_sessions, me.user.id) == 0

    def test_two_gears_of_one_type_are_refused(self, me, committed_sessions):
        with committed_sessions() as db:
            first = make_gear(db, me.user.id, nickname="One", gear_type="wetsuit")
            second = make_gear(db, me.user.id, nickname="Two", gear_type="wetsuit")
            db.commit()

        response = me.client.post(_URL, json={**_BODY, "gear_ids": [str(first.id), str(second.id)]})

        assert response.status_code == 400
        assert _count(committed_sessions, me.user.id) == 0


class TestValidation:
    @pytest.mark.parametrize(
        "field",
        [
            "id",
            "user_id",
            "version",
            "source",
            "sources",
            "created_at",
            "end_time",
            "average_speed",
            "pace",
            "calories_method",
            "hide_map",
            "is_hidden",
        ],
    )
    def test_a_field_the_server_owns_is_refused(self, me, committed_sessions, field):
        response = me.client.post(_URL, json={**_BODY, field: 1})

        assert response.status_code == 422
        assert _count(committed_sessions, me.user.id) == 0

    @pytest.mark.parametrize(
        "changes",
        [
            {"activity_type": "multisport"},
            {"activity_type": "no_such_sport"},
            {"start_time": "2026-03-10T07:10:00"},
            {"timezone": "Not/AZone"},
            {"duration_seconds": 0},
            {"duration_seconds": 7 * 24 * 3600 + 1},
            {"distance": -1},
            {"elevation_gain": -1},
            {"calories": -1},
            {"distance": 2**31},
            {"elevation_gain": 2**31},
            {"calories": 2**31},
            {"workout_rpe": 9},
            {"workout_feeling": 101},
            {"name": ""},
        ],
        ids=[
            "multisport",
            "unknown-sport",
            "naive-start",
            "unknown-timezone",
            "no-duration",
            "over-a-week",
            "negative-distance",
            "negative-elevation",
            "negative-calories",
            "distance-past-int4",
            "elevation-past-int4",
            "calories-past-int4",
            "rpe-below-range",
            "feeling-above-range",
            "empty-name",
        ],
    )
    def test_a_body_that_breaks_a_rule_is_a_validation_error(self, me, committed_sessions, changes):
        response = me.client.post(_URL, json={**_BODY, **changes})

        assert response.status_code == 422
        assert _count(committed_sessions, me.user.id) == 0

    def test_a_duration_of_a_week_is_accepted(self, me):
        assert me.client.post(_URL, json={**_BODY, "duration_seconds": 7 * 24 * 3600}).status_code == 201


class TestIdempotency:
    def test_a_replay_with_the_same_key_answers_the_same_and_stores_one_activity(self, me, committed_sessions):
        headers = {"Idempotency-Key": '"manual-0001"'}

        first = me.client.post(_URL, json=_BODY, headers=headers)
        second = me.client.post(_URL, json=_BODY, headers=headers)

        assert first.status_code == second.status_code == 201
        assert second.content == first.content
        assert second.headers["Location"] == first.headers["Location"]
        assert _count(committed_sessions, me.user.id) == 1

    def test_the_same_key_with_another_body_is_refused(self, me, committed_sessions):
        headers = {"Idempotency-Key": '"manual-0002"'}
        me.client.post(_URL, json=_BODY, headers=headers)

        response = me.client.post(_URL, json={**_BODY, "name": "Another"}, headers=headers)

        assert response.status_code == 422
        assert _count(committed_sessions, me.user.id) == 1


class TestSameEffort:
    def test_an_overlapping_activity_of_a_compatible_sport_refuses_the_entry_with_its_id(self, me, committed_sessions):
        with committed_sessions() as db:
            existing = make_activity(
                db,
                me.user.id,
                activity_type=activity_constants.ActivityType.LAP_SWIMMING.stored,
                start_time=_START,
                end_time=_START + timedelta(minutes=30),
            )
            db.commit()

        response = me.client.post(_URL, json=_BODY)

        assert response.status_code == 409
        problem = response.json()
        assert problem["type"] == "urn:endurain:error:same-effort-exists"
        assert problem["activity_id"] == str(existing.id)
        assert _count(committed_sessions, me.user.id) == 1

    def test_an_overlapping_activity_of_an_incompatible_sport_does_not_refuse_it(self, me, committed_sessions):
        with committed_sessions() as db:
            make_activity(
                db,
                me.user.id,
                activity_type=activity_constants.ActivityType.RUN.stored,
                start_time=_START,
                end_time=_START + timedelta(minutes=30),
            )
            db.commit()

        assert me.client.post(_URL, json=_BODY).status_code == 201

    def test_another_users_activity_does_not_refuse_it(self, me, make_signed_in, committed_sessions):
        other = make_signed_in()
        with committed_sessions() as db:
            make_activity(
                db,
                other.user.id,
                activity_type=activity_constants.ActivityType.LAP_SWIMMING.stored,
                start_time=_START,
                end_time=_START + timedelta(minutes=30),
            )
            db.commit()

        assert me.client.post(_URL, json=_BODY).status_code == 201


class TestAccess:
    def test_an_anonymous_request_is_401(self, client):
        assert client.post(_URL, json=_BODY).status_code == 401

    def test_a_key_without_the_write_scope_is_403(self, app, me, committed_sessions):
        with committed_sessions() as db:
            key, raw_key = make_api_key(db, me.user, scopes=[api_keys_constants.ApiKeyScope.ACTIVITIES_READ])
            db.commit()
        holder = key_client(app, me.user, key, raw_key)

        response = holder.client.post(_URL, json=_BODY)

        assert response.status_code == 403
        assert _count(committed_sessions, me.user.id) == 0

    def test_a_key_with_the_write_scope_creates_the_activity(self, app, me, committed_sessions):
        with committed_sessions() as db:
            key, raw_key = make_api_key(db, me.user, scopes=[api_keys_constants.ApiKeyScope.ACTIVITIES_WRITE])
            db.commit()
        holder = key_client(app, me.user, key, raw_key)

        assert holder.client.post(_URL, json=_BODY).status_code == 201


class TestRouting:
    def test_post_and_the_bulk_edit_patch_of_the_collection_each_reach_their_route(self, me, committed_sessions):
        created = me.client.post(_URL, json=_BODY)
        assert created.status_code == 201

        edited = me.client.patch(_URL, json={"visibility": "private"})

        assert edited.status_code == 202, edited.text
        assert me.client.put(_URL, json=_BODY).status_code == 405


class TestCalories:
    @pytest.fixture(autouse=True)
    def _subscribers(self, me, committed_sessions):
        with committed_sessions() as db:
            make_health_weight(db, me.user.id)
            db.commit()
        calories_subscribers.register_bus_subscribers(platform_runtime.get_active_platform().events)

    def test_calories_left_out_are_estimated_from_the_sport(self, me, committed_sessions):
        response = me.client.post(_URL, json=_BODY)

        [row] = _rows(committed_sessions, me.user.id)
        assert str(row.id) == response.json()["id"]
        assert row.calories is not None
        assert row.calories_method == activity_constants.CaloriesMethod.MET.stored

    def test_calories_given_are_kept_as_recorded(self, me, committed_sessions):
        response = me.client.post(_URL, json={**_BODY, "calories": 321})

        assert response.json()["calories"] == 321
        [row] = _rows(committed_sessions, me.user.id)
        assert (row.calories, row.calories_method) == (321, activity_constants.CaloriesMethod.RECORDED.stored)


def _location_reads_back(user, response) -> bool:
    """Whether the ``Location`` of a create answers the activity it created."""
    read = user.client.get(response.headers["Location"])
    return read.status_code == 200 and read.json()["id"] == response.json()["id"]
