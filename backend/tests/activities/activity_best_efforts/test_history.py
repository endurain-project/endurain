"""The history of one record type: every effort of it that counts, newest first, in keyset slices."""

from datetime import timedelta

import pytest

import modules.activities.activity.constants as activity_constants
from modules.activities.activity_streams.constants import EffortKind
from tests._factories.activities import DEFAULT_START
from tests.activities.activity_best_efforts.conftest import user_url

_Visibility = activity_constants.ActivityVisibility
_Type = activity_constants.ActivityType

_TEN_K = EffortKind.DISTANCE_10K
_FIVE_S = EffortKind.POWER_5S


def _walk(read, viewer, record_type, num_records):
    """Read a history slice by slice and return the ids of each."""
    slices, cursor = [], None
    while True:
        params = {"num_records": num_records, **({"cursor": cursor} if cursor else {})}
        body = read.history(viewer, record_type, **params).json()
        slices.append([item["activity_id"] for item in body["items"]])
        cursor = body["next_cursor"]
        if cursor is None:
            return slices


class TestHistory:
    def test_every_counting_effort_is_listed_newest_first(self, read, stored):
        older = stored({_TEN_K: 2400.0})
        newer = stored({_TEN_K: 2600.0})

        body = read.history("owner", "run_10k").json()

        assert (body["num_records"], body["next_cursor"], body["detail_days"]) == (25, None, None)
        assert body["items"] == [
            {
                "record_type": "run_10k",
                "activity_id": str(activity.id),
                "activity_start_at": start,
                "timezone": "UTC",
                "elapsed_seconds": seconds,
                "distance_meters": 10000.0,
                "average_power_watts": None,
                "duration_seconds": None,
                "elevation_gain_meters": None,
            }
            for activity, start, seconds in (
                (newer, "2025-03-11T08:00:00Z", 2600.0),
                (older, "2025-03-10T08:00:00Z", 2400.0),
            )
        ]

    @pytest.mark.parametrize(
        ("record_type", "field", "value"),
        [
            ("bike_power_5s", "average_power_watts", 700.0),
            ("bike_longest", "distance_meters", 10000),
            ("bike_most_elevation", "elevation_gain_meters", 350),
        ],
    )
    def test_powers_and_whole_activity_records_have_a_history_too(self, read, stored, record_type, field, value):
        ride = stored({_FIVE_S: 700.0}, activity_type=_Type.RIDE.stored, elevation_gain=350)
        stored(activity_type=_Type.RIDE.stored, distance=0)

        [item] = read.history("owner", record_type).json()["items"]

        assert (item["activity_id"], item[field]) == (str(ride.id), value)

    @pytest.mark.parametrize("record_type", ["run_10k", "run_longest"])
    def test_slices_follow_the_cursor_through_activities_that_started_together(self, read, stored, record_type):
        together = [stored({_TEN_K: 2500.0}, start=DEFAULT_START) for _ in range(3)]
        later = stored({_TEN_K: 2500.0}, start=DEFAULT_START + timedelta(days=1))
        expected = [str(later.id), *sorted((str(activity.id) for activity in together), reverse=True)]

        slices = _walk(read, "owner", record_type, num_records=3)

        assert slices == [expected[:3], expected[3:]]

    def test_the_record_type_is_required_and_one_of_the_catalogue(self, read, people):
        assert read.history("owner", "run_2k").status_code == 422
        url = f"{user_url(people.owner.id)}/best-efforts"
        assert read.client("owner").get(url).status_code == 422

    @pytest.mark.parametrize("params", [{"num_records": 0}, {"num_records": 201}])
    def test_a_slice_size_out_of_range_is_a_validation_error(self, read, params):
        assert read.history("owner", "run_10k", **params).status_code == 422

    def test_a_cursor_the_server_did_not_give_is_refused(self, read):
        response = read.history("owner", "run_10k", cursor="nonsense")

        assert response.status_code == 400

    @pytest.mark.parametrize("record_type", ["run_10k", "run_longest"])
    def test_a_hidden_location_withholds_the_zone_from_others(self, read, stored, record_type):
        stored({EffortKind.DISTANCE_10K: 3000}, distance=10000, timezone="Asia/Tokyo", hide_location=True)

        [seen] = read.history("follower", record_type).json()["items"]
        [own] = read.history("owner", record_type).json()["items"]

        assert (seen["timezone"], own["timezone"]) == (None, "Asia/Tokyo")

    def test_an_activity_with_a_hidden_start_time_is_left_out_for_others(self, read, stored):
        dated = stored({_TEN_K: 2600.0})
        undated = stored({_TEN_K: 2400.0}, hide_start_time=True)

        for record_type in ("run_10k", "run_longest"):
            assert read.listed("follower", record_type) == [str(dated.id)]
            assert read.listed("owner", record_type) == [str(undated.id), str(dated.id)]

    def test_a_slice_stays_full_when_efforts_are_left_out(self, read, stored):
        shown = []
        for index in range(6):
            activity = stored({_TEN_K: 2600.0}, hide_start_time=bool(index % 2))
            if not index % 2:
                shown.append(str(activity.id))

        assert _walk(read, "follower", "run_10k", num_records=2) == [shown[::-1][:2], shown[::-1][2:]]
