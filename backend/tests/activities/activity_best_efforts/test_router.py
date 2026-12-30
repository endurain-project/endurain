"""The best efforts of one activity, on their own route and in the activity detail: what is listed, ranks and masks."""

import uuid

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_detail.schema as activity_detail_schema
from modules.activities.activity_streams.constants import EffortKind
from tests._factories.activities import DEFAULT_START, make_best_efforts, make_multisport
from tests._factories.server_settings import edit_server_settings

_Visibility = activity_constants.ActivityVisibility
_Type = activity_constants.ActivityType

_ONE_K = EffortKind.DISTANCE_1K
_TEN_K = EffortKind.DISTANCE_10K
_FIVE_S = EffortKind.POWER_5S


class TestRows:
    def test_the_owner_gets_the_efforts_in_catalogue_order_with_where_they_lie_and_their_ranks(self, read, stored):
        activity = stored({_TEN_K: 2600.0, _ONE_K: 250.0})

        body = read.activity("owner", activity.id).json()

        assert (body["total"], body["page"], body["num_records"], body["next"], body["detail_locked"]) == (
            3,
            1,
            200,
            None,
            False,
        )
        assert body["items"][0] == {
            "record_type": "run_1k",
            "activity_id": str(activity.id),
            "activity_start_at": "2025-03-10T08:00:00Z",
            "timezone": "UTC",
            "elapsed_seconds": 250.0,
            "distance_meters": 1000.0,
            "average_power_watts": None,
            "duration_seconds": None,
            "elevation_gain_meters": None,
            "start_offset_seconds": 1.0,
            "end_offset_seconds": 251.0,
            "rank_when_set": 1,
        }
        assert [row["record_type"] for row in body["items"]] == ["run_1k", "run_10k", "run_longest"]
        assert body["items"][2] == {
            "record_type": "run_longest",
            "activity_id": str(activity.id),
            "activity_start_at": "2025-03-10T08:00:00Z",
            "timezone": "UTC",
            "elapsed_seconds": None,
            "distance_meters": 10000.0,
            "average_power_watts": None,
            "duration_seconds": None,
            "elevation_gain_meters": None,
            "start_offset_seconds": None,
            "end_offset_seconds": None,
            "rank_when_set": 1,
        }

    def test_a_ride_lists_its_distances_powers_longest_distance_and_elevation(self, read, stored):
        ride = stored({_TEN_K: 900.0, _FIVE_S: 700.0}, activity_type=_Type.RIDE.stored, elevation_gain=350)

        rows = read.rows("owner", ride.id)

        assert list(rows) == ["bike_10k", "bike_longest", "bike_most_elevation", "bike_power_5s"]
        assert (rows["bike_power_5s"]["average_power_watts"], rows["bike_power_5s"]["duration_seconds"]) == (700.0, 5)
        assert rows["bike_most_elevation"]["elevation_gain_meters"] == 350

    def test_a_page_holds_its_slice_and_names_the_next_one(self, read, stored):
        activity = stored({_ONE_K: 250.0, _TEN_K: 2600.0})

        body = read.activity("owner", activity.id, num_records=1, page_number=2).json()

        assert ([row["record_type"] for row in body["items"]], body["total"], body["next"]) == (["run_10k"], 3, 3)

    def test_an_activity_the_caller_may_not_read_is_the_404_of_a_missing_one(self, read, stored):
        private = stored({_TEN_K: 2600.0}, visibility=_Visibility.PRIVATE)

        refused = read.activity("stranger", private.id)
        missing = read.activity("stranger", uuid.uuid4())

        assert (refused.status_code, missing.status_code) == (404, 404)
        assert (refused.json()["type"], refused.json()["detail"]) == (missing.json()["type"], missing.json()["detail"])
        assert read.activity("owner", "not-a-uuid").status_code == 422

    def test_a_follower_gets_the_same_rows_and_ranks_as_the_owner(self, read, stored):
        activity = stored({_TEN_K: 2600.0}, visibility=_Visibility.FOLLOWERS)

        rows = read.rows("follower", activity.id)

        assert rows == read.rows("owner", activity.id)
        assert {name: row["rank_when_set"] for name, row in rows.items()} == {"run_10k": 1, "run_longest": 1}

    @pytest.mark.parametrize("flag", ["hide_pace", "hide_speed"])
    def test_a_hidden_pace_or_speed_clears_the_time_of_a_distance_and_where_it_lies(self, read, stored, flag):
        ride = stored({_TEN_K: 900.0, _FIVE_S: 700.0}, activity_type=_Type.RIDE.stored, **{flag: True})

        seen = read.rows("follower", ride.id)
        own = read.rows("owner", ride.id)

        distance, power = seen["bike_10k"], seen["bike_power_5s"]
        assert (distance["rank_when_set"], power["rank_when_set"]) == (None, 1)
        assert (distance["elapsed_seconds"], distance["start_offset_seconds"], distance["end_offset_seconds"]) == (
            None,
            None,
            None,
        )
        assert distance["distance_meters"] == 10000.0
        assert (power["average_power_watts"], power["end_offset_seconds"]) == (700.0, 6.0)
        assert own["bike_10k"]["elapsed_seconds"] == 900.0

    def test_a_hidden_power_clears_the_watts_and_where_they_lie(self, read, stored):
        ride = stored({_TEN_K: 900.0, _FIVE_S: 700.0}, activity_type=_Type.RIDE.stored, hide_power=True)

        seen = read.rows("follower", ride.id)

        power = seen["bike_power_5s"]
        assert (power["rank_when_set"], seen["bike_10k"]["rank_when_set"]) == (None, 1)
        assert (power["average_power_watts"], power["start_offset_seconds"], power["end_offset_seconds"]) == (
            None,
            None,
            None,
        )
        assert power["duration_seconds"] == 5
        assert seen["bike_10k"]["elapsed_seconds"] == 900.0
        assert read.rows("owner", ride.id)["bike_power_5s"]["average_power_watts"] == 700.0

    def test_a_hidden_location_withholds_the_zone_of_an_effort(self, read, stored):
        activity = stored({EffortKind.DISTANCE_10K: 3000}, timezone="Asia/Tokyo", hide_location=True)

        assert read.rows("follower", activity.id)["run_10k"]["timezone"] is None
        assert read.rows("owner", activity.id)["run_10k"]["timezone"] == "Asia/Tokyo"

    def test_a_hidden_start_time_is_not_given_with_an_effort(self, read, stored):
        activity = stored({_TEN_K: 2600.0}, hide_start_time=True)

        seen = read.rows("follower", activity.id)
        assert list(seen) == ["run_10k"]
        assert (seen["run_10k"]["activity_start_at"], seen["run_10k"]["rank_when_set"]) == (None, None)
        assert read.rows("owner", activity.id)["run_10k"]["activity_start_at"] == "2025-03-10T08:00:00Z"


class TestRankWhenSet:
    def test_it_counts_the_earlier_activities_that_are_better_or_equal(self, read, stored):
        times = [2500.0, 2400.0, 2500.0, 3000.0, 2000.0]
        activities = [stored({_TEN_K: seconds}) for seconds in times]

        ranks = [read.rows("owner", activity.id)["run_10k"]["rank_when_set"] for activity in activities]

        assert ranks == [1, 1, 3, None, 1]

    def test_more_watts_rank_ahead(self, read, stored):
        watts = [700.0, 600.0, 800.0]
        rides = [stored({_FIVE_S: value}, activity_type=_Type.RIDE.stored) for value in watts]

        ranks = [read.rows("owner", ride.id)["bike_power_5s"]["rank_when_set"] for ride in rides]

        assert ranks == [1, 2, 1]

    def test_activities_that_started_together_rank_by_id(self, read, stored):
        together = [stored({_TEN_K: 2500.0}, start=DEFAULT_START) for _ in range(2)]

        first, second = sorted(together, key=lambda activity: activity.id)

        assert read.rows("owner", first.id)["run_10k"]["rank_when_set"] == 1
        assert read.rows("owner", second.id)["run_10k"]["rank_when_set"] == 2

    def test_another_sport_or_another_record_takes_no_place(self, read, stored):
        stored({_TEN_K: 900.0}, activity_type=_Type.RIDE.stored)
        stored({_TEN_K: 1500.0}, activity_type=_Type.VIRTUAL_RUN.stored)
        stored({_ONE_K: 200.0})
        run = stored({_TEN_K: 2600.0})

        assert read.rows("owner", run.id)["run_10k"]["rank_when_set"] == 1


class TestWholeActivityRecords:
    def test_there_is_a_row_only_with_a_rank_of_three_or_better(self, read, stored):
        longer = [stored(distance=20000) for _ in range(2)]
        third = stored(distance=15000)
        fourth = stored(distance=15000)

        assert [read.rows("owner", run.id)["run_longest"]["rank_when_set"] for run in (*longer, third)] == [1, 2, 3]
        assert read.rows("owner", fourth.id) == {}
        assert read.activity("owner", fourth.id).json()["total"] == 0
        assert read.rows("follower", third.id) == read.rows("owner", third.id)

    def test_a_hidden_elevation_is_no_row_for_others(self, read, stored):
        ride = stored(activity_type=_Type.RIDE.stored, elevation_gain=900, hide_elevation=True)

        assert list(read.rows("follower", ride.id)) == ["bike_longest"]
        assert list(read.rows("owner", ride.id)) == ["bike_longest", "bike_most_elevation"]

    def test_no_distance_and_no_elevation_is_no_record(self, read, stored):
        ride = stored(activity_type=_Type.RIDE.stored, distance=0, elevation_gain=0)
        climb = stored(activity_type=_Type.RIDE.stored, distance=0, elevation_gain=None)

        assert read.rows("owner", ride.id) == {}
        assert read.rows("owner", climb.id) == {}


class TestHiddenActivity:
    def test_its_own_page_lists_its_efforts_without_ranks_or_whole_activity_records(self, read, stored):
        hidden = stored({_TEN_K: 2000.0}, is_hidden=True)

        rows = read.rows("owner", hidden.id)

        assert list(rows) == ["run_10k"]
        assert (rows["run_10k"]["elapsed_seconds"], rows["run_10k"]["rank_when_set"]) == (2000.0, None)
        assert read.activity("follower", hidden.id).status_code == 404

    def test_it_takes_no_place_from_a_later_activity(self, read, stored):
        stored({_TEN_K: 2000.0}, is_hidden=True, distance=30000)
        later = stored({_TEN_K: 2600.0})

        rows = read.rows("owner", later.id)

        assert (rows["run_10k"]["rank_when_set"], rows["run_longest"]["rank_when_set"]) == (1, 1)


class TestCeiling:
    def test_an_unbelievable_effort_is_left_out_takes_no_rank_and_the_others_stay(self, read, stored):
        # 10 km in 1200 s is 30 km/h, a ride saved as a run.
        ride_as_run = stored({_TEN_K: 1200.0, _ONE_K: 150.0})
        run = stored({_TEN_K: 2600.0})

        assert list(read.rows("owner", ride_as_run.id)) == ["run_1k", "run_longest"]
        assert read.rows("owner", run.id)["run_10k"]["rank_when_set"] == 1
        assert read.listed("owner", "run_10k") == [str(run.id)]
        assert [effort["activity_id"] for effort in read.top("owner")["run_10k"]] == [str(run.id)]

    def test_an_effort_at_the_ceiling_counts(self, read, stored):
        fastest = stored({_TEN_K: 10000 / 7.0})
        strongest = stored({_FIVE_S: 2500.0}, activity_type=_Type.RIDE.stored)
        impossible = stored({_FIVE_S: 2501.0}, activity_type=_Type.RIDE.stored, distance=0)

        assert "run_10k" in read.rows("owner", fastest.id)
        assert "bike_power_5s" in read.rows("owner", strongest.id)
        assert read.rows("owner", impossible.id) == {}


class TestSport:
    def test_a_treadmill_run_gets_the_longest_run_only(self, read, stored):
        run = stored({_TEN_K: 2600.0}, activity_type=_Type.TREADMILL_RUN.stored)

        assert list(read.rows("owner", run.id)) == ["run_longest"]

    def test_a_virtual_ride_gets_its_power_only(self, read, stored):
        ride = stored({_TEN_K: 900.0, _FIVE_S: 700.0}, activity_type=_Type.VIRTUAL_RIDE.stored, elevation_gain=500)

        assert list(read.rows("owner", ride.id)) == ["bike_power_5s"]

    def test_an_e_bike_ride_gets_nothing(self, read, stored):
        ride = stored({_TEN_K: 900.0, _FIVE_S: 700.0}, activity_type=_Type.EBIKE_RIDE.stored, elevation_gain=500)

        assert read.rows("owner", ride.id) == {}

    def test_a_multisport_activity_gets_nothing_and_each_leg_its_own_sport(self, committed_sessions, people, read):
        with committed_sessions() as db:
            parent, legs = make_multisport(db, people.owner.id)
            make_best_efforts(db, parent, {_TEN_K: 2600.0})
            swim, _, bike, _, run = legs
            make_best_efforts(db, bike, {_TEN_K: 900.0})
            make_best_efforts(db, run, {_TEN_K: 2600.0})
            db.commit()

        assert read.rows("owner", parent.id) == {}
        assert list(read.rows("owner", swim.id)) == ["swim_open_water_longest"]
        assert list(read.rows("owner", bike.id)) == ["bike_10k", "bike_longest"]
        assert list(read.rows("owner", run.id)) == ["run_10k", "run_longest"]
        assert [effort["activity_id"] for effort in read.top("owner", "bike")["bike_10k"]] == [str(bike.id)]
        assert [effort["activity_id"] for effort in read.top("owner")["run_10k"]] == [str(run.id)]


class TestDetail:
    @pytest.mark.parametrize("viewer", ["owner", "follower"])
    def test_it_carries_the_first_page_of_the_route(self, read, stored, viewer):
        activity = stored({_ONE_K: 250.0, _TEN_K: 2600.0}, hide_pace=True, hide_start_time=True)

        detail = read.detail(viewer, activity.id)

        assert detail.status_code == 200
        assert detail.json()["best_efforts"] == read.activity(viewer, activity.id).json()
        assert detail.json()["best_efforts"]["total"] == (3 if viewer == "owner" else 2)

    def test_the_public_detail_has_none(self, committed_sessions, client, stored):
        with committed_sessions() as db:
            edit_server_settings(db, public_shareable_links=True)
            db.commit()
        activity = stored({_TEN_K: 2600.0})

        response = client.get(f"{core_config.ROOT_PATH}/public/activities/{activity.id}/detail")

        assert response.status_code == 200
        assert "best_efforts" not in response.json()
        assert "best_efforts" not in activity_detail_schema.PublicActivityDetailRead.model_fields
        assert "best_efforts" in activity_detail_schema.ActivityDetailRead.model_fields

    def test_no_public_route_serves_best_efforts(self, app):
        paths = app.openapi()["paths"]

        assert not [path for path in paths if "/public/" in path and ("best-efforts" in path or "records" in path)]
