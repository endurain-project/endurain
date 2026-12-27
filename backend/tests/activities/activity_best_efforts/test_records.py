"""A user's records: the best three of every record type of a sport, and whose activities count for whom."""

import uuid

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
from modules.activities.activity_streams.constants import EffortKind
from tests._factories.activities import make_best_efforts, make_multisport
from tests._factories.users import make_user
from tests.activities.activity_best_efforts.conftest import activity_url, user_url

_Visibility = activity_constants.ActivityVisibility
_Type = activity_constants.ActivityType

_ONE_K = EffortKind.DISTANCE_1K
_TEN_K = EffortKind.DISTANCE_10K
_FIVE_S = EffortKind.POWER_5S
_IF_MATCH = {"If-Match": '"1"'}


def _ids(efforts):
    return [effort["activity_id"] for effort in efforts]


def _ride(stored, **overrides):
    return stored({_TEN_K: 900.0, _FIVE_S: 700.0}, activity_type=_Type.RIDE.stored, elevation_gain=350, **overrides)


class TestRecords:
    @pytest.mark.parametrize(
        ("sport", "record_types"),
        [
            (
                "run",
                "run_400m run_1k run_1mile run_5k run_10k run_15k run_10mile run_half_marathon run_30k run_marathon "
                "run_50k run_longest",
            ),
            (
                "bike",
                "bike_10k bike_20k bike_40k bike_100k bike_longest bike_most_elevation bike_power_5s bike_power_1min "
                "bike_power_5min bike_power_20min bike_power_60min",
            ),
            ("swim", "swim_pool_longest swim_open_water_longest"),
        ],
    )
    def test_every_record_type_of_the_sport_is_listed_in_catalogue_order(self, read, sport, record_types):
        response = read.records("owner", sport)

        assert response.status_code == 200
        assert response.json() == {
            "records": [{"record_type": record_type, "efforts": []} for record_type in record_types.split()]
        }

    def test_each_has_the_best_three_best_first(self, read, stored):
        times = [2600.0, 2400.0, 2800.0, 2500.0]
        runs = [stored({_TEN_K: seconds}, distance=10000 + index) for index, seconds in enumerate(times)]

        records = read.top("owner")

        assert _ids(records["run_10k"]) == [str(runs[1].id), str(runs[3].id), str(runs[0].id)]
        assert records["run_10k"][0] == {
            "record_type": "run_10k",
            "activity_id": str(runs[1].id),
            "activity_start_at": "2025-03-11T08:00:00Z",
            "timezone": "UTC",
            "elapsed_seconds": 2400.0,
            "distance_meters": 10000.0,
            "average_power_watts": None,
            "duration_seconds": None,
            "elevation_gain_meters": None,
        }
        assert _ids(records["run_longest"]) == [str(runs[index].id) for index in (3, 2, 1)]
        assert records["run_longest"][0]["distance_meters"] == 10003
        assert records["run_longest"][0]["elapsed_seconds"] is None

    def test_a_ride_takes_the_bike_records(self, read, stored):
        ride = _ride(stored)

        records = read.top("owner", "bike")

        assert records["bike_10k"][0]["elapsed_seconds"] == 900.0
        assert records["bike_longest"][0]["distance_meters"] == 10000
        assert records["bike_most_elevation"][0]["elevation_gain_meters"] == 350
        assert (
            records["bike_power_5s"][0]["average_power_watts"],
            records["bike_power_5s"][0]["duration_seconds"],
        ) == (700.0, 5)
        assert _ids(records["bike_power_5s"]) == [str(ride.id)]

    def test_equal_values_rank_the_earlier_activity_first(self, read, stored):
        runs = [stored({_TEN_K: 2500.0}) for _ in range(4)]

        records = read.top("owner")

        assert _ids(records["run_10k"]) == [str(run.id) for run in runs[:3]]
        assert _ids(records["run_longest"]) == [str(run.id) for run in runs[:3]]

    def test_for_another_viewer_a_hidden_start_time_does_not_place_an_effort_among_equal_ones(self, read, stored):
        undated = stored({_TEN_K: 2500.0}, hide_start_time=True)
        dated = [stored({_TEN_K: 2500.0}) for _ in range(3)]

        seen = read.top("follower")

        assert _ids(seen["run_10k"]) == [str(run.id) for run in dated]
        assert _ids(seen["run_longest"]) == [str(run.id) for run in dated]
        assert _ids(read.top("owner")["run_10k"])[0] == str(undated.id)

    def test_an_unbelievable_effort_takes_no_place_and_the_next_one_takes_it(self, read, stored):
        stored({_TEN_K: 1200.0})
        runs = [stored({_TEN_K: seconds}) for seconds in (2500.0, 2600.0, 2700.0)]

        assert _ids(read.top("owner")["run_10k"]) == [str(run.id) for run in runs]

    def test_another_viewer_gets_the_next_visible_effort_in_the_place_of_one_they_may_not_read(self, read, stored):
        stored({_TEN_K: 2000.0}, visibility=_Visibility.PRIVATE, distance=40000)
        stored({_TEN_K: 2100.0}, is_hidden=True, distance=30000)
        followers = stored({_TEN_K: 2200.0}, visibility=_Visibility.FOLLOWERS)
        public = [stored({_TEN_K: seconds}) for seconds in (2300.0, 2400.0, 2500.0)]

        follower, stranger = read.top("follower"), read.top("stranger")

        assert _ids(follower["run_10k"]) == [str(followers.id), str(public[0].id), str(public[1].id)]
        assert _ids(stranger["run_10k"]) == [str(run.id) for run in public]
        assert _ids(stranger["run_longest"]) == [str(run.id) for run in public]

    def test_a_private_activity_counts_for_its_owner(self, read, stored):
        private = stored({_TEN_K: 2000.0}, visibility=_Visibility.PRIVATE)

        assert _ids(read.top("owner")["run_10k"]) == [str(private.id)]

    def test_a_hidden_activity_leaves_every_read_and_comes_back_when_shown(self, read, stored):
        best = stored({_TEN_K: 2000.0}, distance=30000)
        next_best = stored({_TEN_K: 2600.0})

        hidden = read.client("owner").patch(activity_url(best.id), json={"is_hidden": True}, headers=_IF_MATCH)

        assert hidden.status_code == 200
        assert _ids(read.top("owner")["run_10k"]) == [str(next_best.id)]
        assert _ids(read.top("owner")["run_longest"]) == [str(next_best.id)]
        assert read.listed("owner", "run_10k") == [str(next_best.id)]
        assert read.listed("owner", "run_longest") == [str(next_best.id)]
        assert read.rows("owner", next_best.id)["run_10k"]["rank_when_set"] == 1

        shown = read.client("owner").patch(
            activity_url(best.id), json={"is_hidden": False}, headers={"If-Match": hidden.headers["ETag"]}
        )

        assert shown.status_code == 200
        assert _ids(read.top("owner")["run_10k"]) == [str(best.id), str(next_best.id)]
        assert read.rows("owner", next_best.id)["run_10k"]["rank_when_set"] == 2


class TestHiddenDetails:
    @pytest.mark.parametrize(
        ("flag", "left_out"),
        [
            ("hide_pace", {"bike_10k"}),
            ("hide_speed", {"bike_10k"}),
            ("hide_power", {"bike_power_5s"}),
            ("hide_elevation", {"bike_most_elevation"}),
            ("hide_hr", set()),
            ("hide_location", set()),
            ("hide_map", set()),
            ("hide_cadence", set()),
            ("hide_calories", set()),
            ("hide_laps", set()),
            ("hide_workout_sets_steps", set()),
            ("hide_gear", set()),
        ],
    )
    def test_a_flag_takes_its_records_from_others_and_not_from_the_owner(self, read, stored, flag, left_out):
        _ride(stored, **{flag: True})
        everything = {"bike_10k", "bike_longest", "bike_most_elevation", "bike_power_5s"}

        seen = {record_type for record_type, efforts in read.top("follower", "bike").items() if efforts}
        own = {record_type for record_type, efforts in read.top("owner", "bike").items() if efforts}

        assert own == everything
        assert seen == everything - left_out
        for record_type in everything:
            assert bool(read.listed("follower", record_type)) is (record_type not in left_out)
            assert read.listed("owner", record_type)

    def test_an_effort_carries_the_zone_its_date_is_read_in(self, read, stored):
        stored({EffortKind.DISTANCE_10K: 3000}, distance=10000, timezone="Asia/Tokyo")

        for viewer in ("owner", "follower"):
            seen = read.top(viewer)
            assert seen["run_10k"][0]["timezone"] == "Asia/Tokyo"
            assert seen["run_longest"][0]["timezone"] == "Asia/Tokyo"

    def test_a_hidden_location_keeps_the_record_without_its_zone(self, read, stored):
        stored({EffortKind.DISTANCE_10K: 3000}, distance=10000, timezone="Asia/Tokyo", hide_location=True)

        seen = read.top("follower")
        assert (seen["run_10k"][0]["timezone"], seen["run_longest"][0]["timezone"]) == (None, None)
        assert seen["run_10k"][0]["activity_start_at"] is not None
        assert read.top("owner")["run_10k"][0]["timezone"] == "Asia/Tokyo"

    def test_a_hidden_start_time_keeps_the_record_without_its_date(self, read, stored):
        run = stored({_TEN_K: 2600.0}, hide_start_time=True)

        seen = read.top("follower")

        assert (_ids(seen["run_10k"]), seen["run_10k"][0]["activity_start_at"]) == ([str(run.id)], None)
        assert (_ids(seen["run_longest"]), seen["run_longest"][0]["activity_start_at"]) == ([str(run.id)], None)
        assert read.top("owner")["run_10k"][0]["activity_start_at"] == "2025-03-10T08:00:00Z"


class TestSport:
    def test_only_the_types_a_record_counts_take_its_places(self, read, stored):
        treadmill = stored({_TEN_K: 2000.0}, activity_type=_Type.TREADMILL_RUN.stored, distance=12000)
        virtual = stored({_TEN_K: 900.0, _FIVE_S: 900.0}, activity_type=_Type.VIRTUAL_RIDE.stored, elevation_gain=900)
        stored({_TEN_K: 800.0, _FIVE_S: 999.0}, activity_type=_Type.EBIKE_RIDE.stored, elevation_gain=999)

        runs, rides = read.top("owner"), read.top("owner", "bike")

        assert runs["run_10k"] == []
        assert _ids(runs["run_longest"]) == [str(treadmill.id)]
        assert _ids(rides["bike_power_5s"]) == [str(virtual.id)]
        assert [rides[name] for name in ("bike_10k", "bike_longest", "bike_most_elevation")] == [[], [], []]

    def test_a_multisport_activity_adds_nothing_to_its_legs(self, committed_sessions, people, read):
        with committed_sessions() as db:
            parent, legs = make_multisport(db, people.owner.id)
            make_best_efforts(db, parent, {_TEN_K: 2000.0})
            db.commit()
        swim, _, bike, _, run = legs

        assert _ids(read.top("owner")["run_longest"]) == [str(run.id)]
        assert read.top("owner")["run_10k"] == []
        assert _ids(read.top("owner", "bike")["bike_longest"]) == [str(bike.id)]
        assert _ids(read.top("owner", "swim")["swim_open_water_longest"]) == [str(swim.id)]

    def test_changing_the_sport_moves_the_efforts_at_once(self, read, stored):
        activity = stored({_TEN_K: 2000.0})

        changed = read.client("owner").patch(
            activity_url(activity.id), json={"activity_type": "ride"}, headers=_IF_MATCH
        )

        assert changed.status_code == 200
        assert read.top("owner")["run_10k"] == []
        assert _ids(read.top("owner", "bike")["bike_10k"]) == [str(activity.id)]

    def test_an_activity_entered_by_hand_counts_for_its_distance_and_elevation(self, committed_sessions, people, read):
        response = read.client("owner").post(
            f"{core_config.ROOT_PATH}/activities",
            json={
                "name": "Typed in",
                "activity_type": "ride",
                "start_time": "2025-03-10T08:00:00Z",
                "timezone": "UTC",
                "duration_seconds": 3600,
                "distance": 30000,
                "elevation_gain": 400,
            },
        )
        assert response.status_code == 201, response.text
        activity_id = response.json()["id"]

        rides = read.top("owner", "bike")
        assert rides["bike_longest"][0]["distance_meters"] == 30000
        assert rides["bike_most_elevation"][0]["elevation_gain_meters"] == 400

        corrected = read.client("owner").patch(
            activity_url(activity_id), json={"distance": 3000}, headers={"If-Match": response.headers["ETag"]}
        )

        assert corrected.status_code == 200, corrected.text
        assert read.top("owner", "bike")["bike_longest"][0]["distance_meters"] == 3000
        assert read.rows("owner", uuid.UUID(activity_id))["bike_longest"]["distance_meters"] == 3000


class TestOwnerOfTheRecords:
    @pytest.mark.parametrize(
        "state",
        [None, {"active": False}, {"active": False, "pending_admin_approval": True}],
        ids=["missing", "inactive", "awaiting approval"],
    )
    @pytest.mark.parametrize("route", ["records", "history"])
    def test_a_user_others_may_not_look_up_is_not_found(self, committed_sessions, read, state, route):
        user_id = uuid.uuid4()
        if state is not None:
            with committed_sessions() as db:
                user_id = make_user(db, **state).id
                db.commit()

        if route == "records":
            response = read.records("stranger", user_id=user_id)
        else:
            response = read.history("stranger", "run_10k", user_id=user_id)

        assert response.status_code == 404
        assert response.json()["type"] == "urn:endurain:error:not-found"

    @pytest.mark.parametrize("sport", ["walk", "", None])
    def test_the_sport_is_required_and_one_with_records(self, read, people, sport):
        url = f"{user_url(people.owner.id)}/records"
        params = {} if sport is None else {"sport": sport}

        assert read.client("owner").get(url, params=params).status_code == 422
