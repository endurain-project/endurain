"""Editing what the athlete entered by hand: the measured fields, which a recording of the activity owns."""

import uuid
from datetime import UTC, datetime, timedelta

import jasil.runtime as platform_runtime
import pytest
from sqlalchemy import select

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.events as activity_events
import modules.activities.activity.models as activity_models
import modules.activities.activity_calories.subscribers as calories_subscribers
from tests._factories.activities import make_activity
from tests._factories.health import make_health_weight

_URL = f"{core_config.ROOT_PATH}/activities"
_START = datetime(2026, 3, 10, 7, 10, tzinfo=UTC)
_BODY = {
    "name": "Morning swim",
    "activity_type": "lap_swimming",
    "start_time": "2026-03-10T07:10:00Z",
    "timezone": "Europe/Lisbon",
    "duration_seconds": 1800,
    "distance": 1500,
}
_MEASURED = {
    "distance": 2000,
    "start_time": "2026-03-10T08:00:00Z",
    "duration_seconds": 3000,
    "elevation_gain": 5,
    "calories": 400,
}


@pytest.fixture
def me(make_signed_in):
    """A signed-in regular user."""
    return make_signed_in()


def _create(user, **changes) -> dict:
    response = user.client.post(_URL, json={**_BODY, **changes})
    assert response.status_code == 201, response.text
    return response.json()


def _patch(user, activity: dict, body: dict, *, version: int | None = None):
    return user.client.patch(
        f"{_URL}/{activity['id']}", json=body, headers={"If-Match": f'"{version or activity["version"]}"'}
    )


def _row(sessions, activity_id: str) -> activity_models.Activity:
    with sessions() as db:
        return db.scalars(
            select(activity_models.Activity).where(activity_models.Activity.id == uuid.UUID(activity_id))
        ).one()


def _add_source(sessions, activity: dict, user_id: uuid.UUID, **values) -> None:
    with sessions() as db:
        db.add(activity_models.ActivitySource(activity_id=uuid.UUID(activity["id"]), user_id=user_id, **values))
        db.commit()


@pytest.fixture
def updated():
    """The ``activity.updated`` events the bus delivered so far."""
    delivered: list = []
    platform_runtime.get_active_platform().events.subscribe(activity_events.ACTIVITY_UPDATED, delivered.append)
    return delivered


class TestMeasuredFields:
    def test_every_field_is_stored_and_the_derived_values_follow(self, me, committed_sessions):
        activity = _create(me)

        response = _patch(me, activity, _MEASURED)

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["version"] == activity["version"] + 1
        assert response.headers["ETag"] == f'"{body["version"]}"'
        assert (body["distance"], body["elevation_gain"], body["calories"]) == (2000, 5, 400)
        assert body["start_time"] == "2026-03-10T08:00:00Z"
        assert body["end_time"] == "2026-03-10T08:50:00Z"
        assert (body["total_elapsed_time"], body["total_timer_time"]) == (3000, 3000)
        assert body["average_speed"] == pytest.approx(2000 / 3000)
        assert body["pace"] == pytest.approx(3000 / 2000)
        row = _row(committed_sessions, activity["id"])
        assert row.calories_method == activity_constants.CaloriesMethod.RECORDED.stored
        assert me.client.get(f"{_URL}/{activity['id']}").json()["end_time"] == "2026-03-10T08:50:00Z"

    def test_a_start_alone_moves_the_activity_and_keeps_its_duration(self, me):
        activity = _create(me)

        body = _patch(me, activity, {"start_time": "2026-03-11T09:00:00Z"}).json()

        assert (body["start_time"], body["end_time"]) == ("2026-03-11T09:00:00Z", "2026-03-11T09:30:00Z")
        assert (body["total_elapsed_time"], body["total_timer_time"]) == (1800, 1800)

    def test_a_start_with_an_offset_is_stored_as_the_same_instant(self, me):
        activity = _create(me)

        body = _patch(me, activity, {"start_time": "2026-03-10T09:10:00+02:00"}).json()

        assert body["start_time"] == "2026-03-10T07:10:00Z"

    def test_a_distance_alone_recomputes_speed_and_pace_from_the_stored_duration(self, me):
        activity = _create(me)

        body = _patch(me, activity, {"distance": 3600}).json()

        assert body["average_speed"] == pytest.approx(2.0)
        assert body["pace"] == pytest.approx(0.5)
        assert body["end_time"] == activity["end_time"]

    def test_a_distance_of_zero_leaves_speed_and_pace_null(self, me):
        activity = _create(me)

        body = _patch(me, activity, {"distance": 0}).json()

        assert (body["distance"], body["average_speed"], body["pace"]) == (0, None, None)

    def test_a_distance_given_to_an_activity_that_had_none_gets_speed_and_pace(self, me):
        activity = _create(me, distance=0)
        assert activity["average_speed"] is None

        body = _patch(me, activity, {"distance": 1800}).json()

        assert body["average_speed"] == pytest.approx(1.0)

    def test_the_event_names_the_columns_written(self, me, updated):
        activity = _create(me)

        _patch(me, activity, _MEASURED)

        [event] = updated
        assert event.payload["changed_fields"] == [
            "average_speed",
            "calories",
            "calories_method",
            "distance",
            "elevation_gain",
            "end_time",
            "pace",
            "start_time",
            "total_elapsed_time",
            "total_timer_time",
        ]

    @pytest.mark.parametrize(
        ("body", "columns"),
        [
            ({"distance": 10}, ["average_speed", "distance", "pace"]),
            ({"elevation_gain": 3}, ["elevation_gain"]),
            ({"calories": 3}, ["calories", "calories_method"]),
            (
                {"duration_seconds": 60},
                ["average_speed", "end_time", "pace", "total_elapsed_time", "total_timer_time"],
            ),
            ({"start_time": "2026-03-12T07:00:00Z"}, ["end_time", "start_time"]),
            ({"name": "Renamed", "calories": 3}, ["calories", "calories_method", "name"]),
        ],
        ids=["distance", "elevation", "calories", "duration", "start", "with-a-name"],
    )
    def test_the_event_names_only_what_the_edit_wrote(self, me, updated, body, columns):
        activity = _create(me)

        assert _patch(me, activity, body).status_code == 200

        assert updated[-1].payload["changed_fields"] == columns


class TestRefusals:
    def test_an_activity_a_recording_replaced_is_refused_and_left_as_it_is(self, me, committed_sessions):
        activity = _create(me)
        _add_source(
            committed_sessions,
            activity,
            me.user.id,
            kind="file",
            file_sha256="a" * 64,
            session_start=_START,
            precedence=activity_constants.SOURCE_PRECEDENCE_DEVICE_FILE,
        )

        response = _patch(me, activity, {"distance": 1, "name": "Renamed"})

        assert response.status_code == 409
        assert response.json()["type"] == "urn:endurain:error:measured-by-recording"
        row = _row(committed_sessions, activity["id"])
        assert (row.distance, row.name, row.version) == (1500, "Morning swim", activity["version"])

    @pytest.mark.parametrize("field", list(_MEASURED))
    def test_each_measured_field_is_refused_on_an_activity_with_a_recording(self, me, committed_sessions, field):
        activity = _create(me)
        _add_source(committed_sessions, activity, me.user.id, kind="strava", external_id="9", precedence=0)

        response = _patch(me, activity, {field: _MEASURED[field]})

        assert response.status_code == 409
        assert response.json()["type"] == "urn:endurain:error:measured-by-recording"

    def test_an_activity_that_was_never_entered_by_hand_is_refused(self, me, committed_sessions):
        with committed_sessions() as db:
            activity = make_activity(db, me.user.id)
            db.commit()

        response = me.client.patch(
            f"{_URL}/{activity.id}", json={"distance": 1}, headers={"If-Match": f'"{activity.version}"'}
        )

        assert response.status_code == 409
        assert response.json()["type"] == "urn:endurain:error:measured-by-recording"

    def test_the_other_fields_still_edit_an_activity_with_a_recording(self, me, committed_sessions):
        activity = _create(me)
        _add_source(committed_sessions, activity, me.user.id, kind="strava", external_id="9", precedence=0)

        response = _patch(me, activity, {"name": "Renamed", "description": "Easy"})

        assert response.status_code == 200
        assert response.json()["name"] == "Renamed"

    def test_the_other_fields_still_edit_an_activity_entered_by_hand(self, me):
        activity = _create(me)

        body = _patch(me, activity, {"name": "Renamed", "visibility": "private"}).json()

        assert (body["name"], body["visibility"], body["distance"]) == ("Renamed", "private", 1500)

    def test_a_stale_etag_is_412_and_nothing_is_written(self, me, committed_sessions):
        activity = _create(me)

        response = _patch(me, activity, {"distance": 1}, version=activity["version"] + 5)

        assert response.status_code == 412
        assert _row(committed_sessions, activity["id"]).distance == 1500

    def test_another_users_activity_is_404(self, me, make_signed_in):
        activity = _create(me)

        assert _patch(make_signed_in(), activity, {"distance": 1}).status_code == 404

    @pytest.mark.parametrize(
        "field",
        ["end_time", "average_speed", "pace", "calories_method", "total_timer_time", "total_elapsed_time", "version"],
    )
    def test_a_field_the_server_derives_is_refused(self, me, committed_sessions, field):
        activity = _create(me)

        response = _patch(me, activity, {field: 1})

        assert response.status_code == 422
        assert _row(committed_sessions, activity["id"]).version == activity["version"]

    @pytest.mark.parametrize(
        "changes",
        [
            {"duration_seconds": 0},
            {"duration_seconds": 7 * 24 * 3600 + 1},
            {"distance": -1},
            {"elevation_gain": -1},
            {"calories": -1},
            {"distance": 2**31},
            {"elevation_gain": 2**31},
            {"calories": 2**31},
            {"start_time": "2026-03-10T07:10:00"},
            {"distance": None},
            {"start_time": None},
            {"duration_seconds": None},
            {"elevation_gain": None},
            {"calories": None},
        ],
        ids=[
            "no-duration",
            "over-a-week",
            "negative-distance",
            "negative-elevation",
            "negative-calories",
            "distance-past-int4",
            "elevation-past-int4",
            "calories-past-int4",
            "naive-start",
            "null-distance",
            "null-start",
            "null-duration",
            "null-elevation",
            "null-calories",
        ],
    )
    def test_a_value_that_breaks_a_rule_is_a_validation_error(self, me, committed_sessions, changes):
        activity = _create(me)

        response = _patch(me, activity, changes)

        assert response.status_code == 422
        assert _row(committed_sessions, activity["id"]).version == activity["version"]

    def test_a_manual_activity_that_is_a_leg_refuses_the_measured_fields(self, me, committed_sessions):
        with committed_sessions() as db:
            parent = make_activity(
                db,
                me.user.id,
                activity_type=activity_constants.ActivityType.MULTISPORT.stored,
                start_time=_START,
                end_time=_START + timedelta(hours=2),
                distance=20000,
            )
            leg = make_activity(
                db,
                me.user.id,
                parent_activity_id=parent.id,
                source=activity_contracts.MANUAL_SOURCE,
                activity_type=activity_constants.ActivityType.RUN.stored,
                start_time=_START,
                end_time=_START + timedelta(hours=1),
                distance=10000,
            )
            db.commit()
        read = me.client.get(f"{_URL}/{leg.id}")

        response = me.client.patch(
            f"{_URL}/{leg.id}", json={"distance": 99000}, headers={"If-Match": read.headers["ETag"]}
        )

        assert response.status_code == 409
        assert "multisport" in response.json()["detail"]
        assert _row(committed_sessions, str(leg.id)).distance == 10000
        assert me.client.get(f"{_URL}/{parent.id}").json()["distance"] == 20000

    def test_the_bulk_edit_does_not_take_the_measured_fields(self, me):
        _create(me)

        for field, value in _MEASURED.items():
            assert me.client.patch(_URL, json={field: value}).status_code == 422, field


class TestSameEffort:
    def test_a_start_into_the_effort_of_another_activity_is_refused_with_its_id(self, me, committed_sessions):
        first = _create(me)
        second = _create(me, start_time="2026-03-10T12:00:00Z")

        response = _patch(me, second, {"start_time": "2026-03-10T07:12:00Z"})

        assert response.status_code == 409
        problem = response.json()
        assert problem["type"] == "urn:endurain:error:same-effort-exists"
        assert problem["activity_id"] == first["id"]
        assert _row(committed_sessions, second["id"]).start_time == datetime(2026, 3, 10, 12, 0, tzinfo=UTC)

    def test_a_duration_into_the_effort_of_another_activity_is_refused(self, me):
        first = _create(me)
        second = _create(me, start_time="2026-03-10T06:00:00Z")

        response = _patch(me, second, {"duration_seconds": 6300})

        assert response.status_code == 409
        assert response.json()["activity_id"] == first["id"]

    def test_moving_within_its_own_effort_is_allowed(self, me):
        activity = _create(me)

        response = _patch(me, activity, {"start_time": "2026-03-10T07:20:00Z", "duration_seconds": 1500})

        assert response.status_code == 200, response.text

    def test_an_edit_that_leaves_the_time_alone_does_not_look_for_the_effort(self, me, committed_sessions):
        first = _create(me)
        with committed_sessions() as db:
            make_activity(
                db,
                me.user.id,
                activity_type=activity_constants.ActivityType.LAP_SWIMMING.stored,
                start_time=_START,
                end_time=_START + timedelta(minutes=30),
            )
            db.commit()

        assert _patch(me, first, {"distance": 100}).status_code == 200

    def test_the_type_the_same_edit_gives_is_the_one_compared(self, me):
        _create(me)
        run = _create(me, activity_type="run", start_time="2026-03-10T12:00:00Z")

        response = _patch(me, run, {"start_time": "2026-03-10T07:20:00Z"})

        assert response.status_code == 200, response.text
        assert response.json()["activity_type"] == "run"

    def test_a_type_change_into_the_effort_of_another_activity_is_refused_with_its_id(self, me, committed_sessions):
        with committed_sessions() as db:
            ride = make_activity(
                db,
                me.user.id,
                activity_type=activity_constants.ActivityType.RIDE.stored,
                start_time=_START,
                end_time=_START + timedelta(minutes=30),
            )
            db.commit()
        run = _create(me, activity_type="run")

        response = _patch(me, run, {"activity_type": "ride"})

        assert response.status_code == 409
        problem = response.json()
        assert problem["type"] == "urn:endurain:error:same-effort-exists"
        assert problem["activity_id"] == str(ride.id)
        row = _row(committed_sessions, run["id"])
        assert (row.activity_type, row.version) == (activity_constants.ActivityType.RUN.stored, run["version"])

    def test_a_type_change_with_no_overlap_is_allowed(self, me):
        activity = _create(me, activity_type="run")

        response = _patch(me, activity, {"activity_type": "ride"})

        assert response.status_code == 200, response.text
        assert response.json()["activity_type"] == "ride"

    def test_a_type_change_to_a_compatible_sport_of_another_activity_is_allowed_outside_its_time(self, me):
        _create(me, activity_type="ride")
        run = _create(me, activity_type="run", start_time="2026-03-10T12:00:00Z")

        assert _patch(me, run, {"activity_type": "ride"}).status_code == 200

    def test_a_type_change_on_an_activity_with_a_recording_is_not_compared(self, me, committed_sessions):
        with committed_sessions() as db:
            make_activity(
                db,
                me.user.id,
                activity_type=activity_constants.ActivityType.RIDE.stored,
                start_time=_START,
                end_time=_START + timedelta(minutes=30),
            )
            db.commit()
        run = _create(me, activity_type="run")
        _add_source(committed_sessions, run, me.user.id, kind="strava", external_id="9", precedence=0)

        response = _patch(me, run, {"activity_type": "ride"})

        assert response.status_code == 200, response.text
        assert response.json()["activity_type"] == "ride"

    def test_another_users_activity_does_not_count(self, me, make_signed_in):
        _create(make_signed_in())
        mine = _create(me, start_time="2026-03-10T12:00:00Z")

        assert _patch(me, mine, {"start_time": "2026-03-10T07:20:00Z"}).status_code == 200


class TestCalories:
    @pytest.fixture(autouse=True)
    def _subscribers(self, me, committed_sessions):
        with committed_sessions() as db:
            make_health_weight(db, me.user.id)
            db.commit()
        calories_subscribers.register_bus_subscribers(platform_runtime.get_active_platform().events)

    def _calories(self, sessions, activity: dict) -> tuple[int | None, int | None]:
        row = _row(sessions, activity["id"])
        return row.calories, row.calories_method

    def test_a_new_duration_settles_estimated_calories_again(self, me, committed_sessions):
        activity = _create(me)
        before = self._calories(committed_sessions, activity)
        assert before[1] == activity_constants.CaloriesMethod.MET.stored

        _patch(me, activity, {"duration_seconds": 3600})

        calories, method = self._calories(committed_sessions, activity)
        assert method == activity_constants.CaloriesMethod.MET.stored
        assert calories == pytest.approx(before[0] * 2, abs=2)

    def test_recorded_calories_are_left_when_the_duration_changes(self, me, committed_sessions):
        activity = _create(me, calories=321)

        _patch(me, activity, {"duration_seconds": 3600})

        assert self._calories(committed_sessions, activity) == (321, activity_constants.CaloriesMethod.RECORDED.stored)

    def test_calories_given_in_the_edit_are_recorded_and_kept(self, me, committed_sessions):
        activity = _create(me)

        _patch(me, activity, {"calories": 500, "duration_seconds": 3600})

        assert self._calories(committed_sessions, activity) == (500, activity_constants.CaloriesMethod.RECORDED.stored)
