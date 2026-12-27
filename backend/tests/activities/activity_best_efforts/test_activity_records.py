"""The ``records`` of an activity read: which places it lists, for whom, and on which reads."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_best_efforts.integration_service as activity_best_efforts_integration
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.crud as activity_streams_crud
from modules.activities.activity_streams.constants import EffortKind
from tests._factories.activities import make_activity, make_best_efforts, make_multisport, make_samples
from tests._factories.followers import make_follow
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import limit_account, make_user

_Visibility = activity_constants.ActivityVisibility
_Type = activity_constants.ActivityType

_ONE_K = EffortKind.DISTANCE_1K
_FIVE_K = EffortKind.DISTANCE_5K
_TEN_K = EffortKind.DISTANCE_10K
_FIVE_S = EffortKind.POWER_5S
_HOUR = EffortKind.POWER_60MIN


def _ranks(records) -> dict[str, int]:
    return {record["record_type"]: record["rank_when_set"] for record in records}


class TestPlaces:
    def test_the_best_place_comes_first_then_the_longest_distance_then_the_whole_activity(self, read, stored):
        stored({_ONE_K: 200.0, _TEN_K: 2400.0}, distance=30000)
        run = stored({_ONE_K: 210.0, _FIVE_K: 1200.0, _TEN_K: 2300.0}, distance=11000)

        records = read.feed("owner", "mine")[str(run.id)]

        assert [(record["record_type"], record["rank_when_set"]) for record in records] == [
            ("run_10k", 1),
            ("run_5k", 1),
            ("run_1k", 2),
            ("run_longest", 2),
        ]
        assert records[0] == {
            "record_type": "run_10k",
            "activity_id": str(run.id),
            "elapsed_seconds": 2300.0,
            "distance_meters": 10000.0,
            "average_power_watts": None,
            "duration_seconds": None,
            "elevation_gain_meters": None,
            "start_offset_seconds": 1.0,
            "end_offset_seconds": 2301.0,
            "thumbnail_position": None,
            "rank_when_set": 1,
        }
        assert (records[-1]["start_offset_seconds"], records[-1]["end_offset_seconds"]) == (None, None)

    def test_a_ride_lists_its_power_after_its_distances_and_elevation(self, read, stored):
        ride = stored(
            {_TEN_K: 900.0, _FIVE_S: 700.0, _HOUR: 250.0}, activity_type=_Type.RIDE.stored, elevation_gain=350
        )

        records = read.feed("owner", "mine")[str(ride.id)]

        assert [record["record_type"] for record in records] == [
            "bike_10k",
            "bike_longest",
            "bike_most_elevation",
            "bike_power_60min",
            "bike_power_5s",
        ]

    def test_a_place_after_the_third_is_not_listed(self, read, stored):
        runs = [stored({_TEN_K: seconds}, distance=0) for seconds in (2000.0, 2100.0, 2200.0, 2300.0)]

        feed = read.feed("owner", "mine")

        assert [_ranks(feed[str(run.id)]) for run in runs] == [{"run_10k": 1}, {"run_10k": 2}, {"run_10k": 3}, {}]

    def test_a_run_and_a_ride_of_one_distance_are_ranked_apart(self, read, stored):
        ride = stored({_TEN_K: 900.0}, activity_type=_Type.RIDE.stored)
        run = stored({_TEN_K: 2600.0})

        feed = read.feed("owner", "mine")

        assert _ranks(feed[str(ride.id)]) == {"bike_10k": 1, "bike_longest": 1}
        assert _ranks(feed[str(run.id)]) == {"run_10k": 1, "run_longest": 1}

    def test_a_multisport_activity_has_the_records_of_its_legs(self, committed_sessions, people, read):
        with committed_sessions() as db:
            parent, legs = make_multisport(db, people.owner.id, visibility=_Visibility.PUBLIC)
            _, _, bike, _, run = legs
            make_best_efforts(db, bike, {_TEN_K: 900.0})
            make_best_efforts(db, run, {_TEN_K: 2600.0})
            db.commit()

        for viewer, scope in (("owner", "mine"), ("follower", "following")):
            records = read.feed(viewer, scope)[str(parent.id)]

            assert {record["record_type"]: record["activity_id"] for record in records} == {
                "bike_10k": str(bike.id),
                "run_10k": str(run.id),
                "swim_open_water_longest": str(legs[0].id),
                "bike_longest": str(bike.id),
                "run_longest": str(run.id),
            }

    @pytest.mark.parametrize("seconds", [(2600.0, 2500.0), (2500.0, 2600.0)])
    def test_two_legs_with_a_place_in_one_record_list_the_better_one(self, committed_sessions, people, read, seconds):
        duathlon = [{"activity_type": _Type.RUN.stored, "distance": 10_000 + leg, "minutes": 45} for leg in range(2)]
        with committed_sessions() as db:
            parent, legs = make_multisport(db, people.owner.id, visibility=_Visibility.PUBLIC, legs=duathlon)
            for leg, value in zip(legs, seconds, strict=True):
                make_best_efforts(db, leg, {_TEN_K: value})
            db.commit()

        records = read.feed("owner", "mine")[str(parent.id)]

        faster = legs[seconds.index(min(seconds))]
        assert [(record["record_type"], record["activity_id"], record["rank_when_set"]) for record in records] == [
            ("run_10k", str(faster.id), 1),
            ("run_longest", str(legs[1].id), 1),
        ]

    def test_each_owner_on_a_feed_is_ranked_among_their_own(self, committed_sessions, people, read, stored):
        run = stored({_TEN_K: 2600.0}, distance=0)
        with committed_sessions() as db:
            other = make_user(db, timezone="UTC")
            make_follow(db, people.follower.id, other.id, accepted=True)
            slower = make_activity(db, other.id, visibility=_Visibility.PUBLIC, distance=0)
            make_best_efforts(db, slower, {_TEN_K: 3000.0})
            db.commit()

        feed = read.feed("follower")

        assert _ranks(feed[str(run.id)]) == _ranks(feed[str(slower.id)]) == {"run_10k": 1}


class TestAnotherViewer:
    @pytest.mark.parametrize(
        "withheld",
        [
            {"visibility": _Visibility.PRIVATE},
            {"hide_pace": True},
            {"hide_speed": True},
            {"hide_start_time": True},
            {"strava_activity_id": 12345},
        ],
        ids=lambda fields: next(iter(fields)),
    )
    def test_a_better_effort_they_may_not_learn_of_takes_no_place(self, read, stored, withheld):
        better = stored({_TEN_K: 2000.0}, distance=0, **withheld)
        run = stored({_TEN_K: 2600.0}, distance=0)

        seen = read.feed("follower")

        assert _ranks(read.feed("owner", "mine")[str(run.id)]) == {"run_10k": 2}
        assert _ranks(seen[str(run.id)]) == {"run_10k": 1}
        assert _ranks(read.rows("follower", run.id).values()) == {"run_10k": 1}
        assert seen.get(str(better.id), []) == []

    def test_a_stranger_does_not_count_what_only_followers_may_see(self, read, stored):
        stored({_TEN_K: 2000.0}, distance=0, visibility=_Visibility.FOLLOWERS)
        run = stored({_TEN_K: 2600.0}, distance=0)

        places = {viewer: read.rows(viewer, run.id)["run_10k"]["rank_when_set"] for viewer in ("follower", "stranger")}

        assert places == {"follower": 2, "stranger": 1}

    def test_hidden_power_and_elevation_take_their_own_records_only(self, read, stored):
        ride = stored(
            {_TEN_K: 900.0, _FIVE_S: 700.0},
            activity_type=_Type.RIDE.stored,
            elevation_gain=350,
            hide_power=True,
            hide_elevation=True,
        )

        assert list(_ranks(read.feed("follower")[str(ride.id)])) == ["bike_10k", "bike_longest"]
        assert len(read.feed("owner", "mine")[str(ride.id)]) == 4


class TestThumbnailPosition:
    """The mark is on the thumbnail a viewer is served, at the end of the effort."""

    @pytest.fixture
    def run(self, committed_sessions, people):
        """A public run with a thumbnail that goes east for 20 s, its best kilometre set as from 4 s to 16 s."""

        def make(**overrides):
            with committed_sessions() as db:
                run = make_activity(db, people.owner.id, visibility=_Visibility.PUBLIC, **overrides)
                offsets = list(range(0, 21_000, 1000))
                make_samples(
                    db, run, offsets, latitude=[38.70] * 21, longitude=[-9.10 + i / 100_000 for i in range(21)]
                )
                activity_streams_crud.create_best_efforts(
                    run.id, [activity_streams_contracts.BestEffort(_ONE_K, 200.0, 4000, 16_000)], db
                )
                activity_integration.set_thumbnail_key(run.id, f"{run.id}.webp", db)
                db.commit()
            return run

        return make

    def test_the_first_record_has_it_at_the_end_of_the_effort_and_the_others_have_none(self, read, run):
        activity = run()

        for viewer, scope in (("owner", "mine"), ("follower", "following")):
            first, *others = read.feed(viewer, scope)[str(activity.id)]

            assert first["record_type"] == "run_1k"
            # 16 s of 20 s along a level line that is centred on the image.
            assert 0.5 < first["thumbnail_position"]["x"] < 1
            assert first["thumbnail_position"]["y"] == pytest.approx(0.5)
            assert [other["record_type"] for other in others if other["thumbnail_position"] is None] == ["run_longest"]

    def test_a_viewer_from_whom_the_map_is_hidden_has_none_and_the_owner_has_it(self, read, run):
        activity = run(hide_map=True)

        theirs = read.feed("follower")[str(activity.id)][0]
        own = read.feed("owner", "mine")[str(activity.id)][0]

        assert theirs["record_type"] == own["record_type"] == "run_1k"
        assert theirs["thumbnail_position"] is None
        assert own["thumbnail_position"] is not None


def test_an_activity_hidden_from_everyone_has_none_and_takes_none(read, stored):
    hidden = stored({_TEN_K: 2000.0}, distance=0, is_hidden=True)
    run = stored({_TEN_K: 2600.0}, distance=0)

    feed = read.feed("owner", "mine")

    assert (feed[str(hidden.id)], _ranks(feed[str(run.id)])) == ([], {"run_10k": 1})


@pytest.mark.parametrize(("viewer", "scope"), [("owner", "mine"), ("follower", "following")])
def test_an_activity_outside_the_detail_limit_has_none_but_still_counts(
    committed_sessions, people, read, stored, viewer, scope
):
    today = datetime.now(UTC)
    old = stored({_TEN_K: 2000.0}, distance=0, start=today - timedelta(days=40))
    new = stored({_TEN_K: 2600.0}, distance=0, start=today - timedelta(days=1))
    without_limit = read.feed(viewer, scope)

    limit_account(committed_sessions, people.owner.id, activity_detail_days=30)
    limited = read.feed(viewer, scope)

    assert (_ranks(without_limit[str(old.id)]), _ranks(without_limit[str(new.id)])) == ({"run_10k": 1}, {"run_10k": 2})
    assert (limited[str(old.id)], limited[str(new.id)]) == ([], without_limit[str(new.id)])


class TestReads:
    @pytest.mark.parametrize("viewer", ["owner", "follower"])
    def test_every_read_that_carries_the_likes_carries_the_same_records(self, read, people, stored, viewer):
        run = stored({_TEN_K: 2600.0})
        root = core_config.ROOT_PATH
        expected = read.feed(viewer, "mine" if viewer == "owner" else "following")[str(run.id)]

        listed = read.client(viewer).get(f"{root}/users/{people.owner.id}/activities").json()["items"]
        single = read.client(viewer).get(f"{root}/activities/{run.id}").json()
        detail = read.detail(viewer, run.id).json()["activity"]

        assert _ranks(expected) == {"run_10k": 1, "run_longest": 1}
        assert [item["records"] for item in listed] == [expected]
        assert single["records"] == detail["records"] == expected

    def test_an_edit_answers_them(self, read, stored):
        run = stored({_TEN_K: 2600.0}, distance=0)
        url = f"{core_config.ROOT_PATH}/activities/{run.id}"
        etag = read.client("owner").get(url).headers["ETag"]

        edited = read.client("owner").patch(url, json={"name": "Renamed"}, headers={"If-Match": etag})

        assert edited.status_code == 200, edited.text
        assert _ranks(edited.json()["records"]) == {"run_10k": 1}

    def test_a_public_link_has_none(self, committed_sessions, client, stored):
        with committed_sessions() as db:
            edit_server_settings(db, public_shareable_links=True)
            db.commit()
        run = stored({_TEN_K: 2600.0})
        url = f"{core_config.ROOT_PATH}/public/activities/{run.id}"

        assert client.get(url).json()["records"] == []
        assert client.get(f"{url}/detail").json()["activity"]["records"] == []


def test_a_page_takes_the_same_number_of_queries_however_many_activities_and_owners(committed_sessions, people):
    with committed_sessions() as db:
        activities = []
        for _ in range(4):
            owner = make_user(db, timezone="UTC")
            for _ in range(3):
                run = make_activity(db, owner.id, visibility=_Visibility.PUBLIC)
                make_best_efforts(db, run, {_TEN_K: 2600.0})
                activities.append(run)
        db.commit()

    def queries(page) -> int:
        statements = []
        with committed_sessions() as db:
            listen = (db.get_bind(), "before_cursor_execute", lambda *args: statements.append(args[2]))
            event.listen(*listen)
            try:
                found = activity_best_efforts_integration.records_for_activities(page, people.stranger.id, db)
            finally:
                event.remove(*listen)
        assert len(found) == len(page)
        return len(statements)

    assert queries(activities[:1]) == queries(activities)


def test_no_activities_is_no_records(db):
    assert activity_best_efforts_integration.records_for_activities([], make_user(db).id, db) == {}
