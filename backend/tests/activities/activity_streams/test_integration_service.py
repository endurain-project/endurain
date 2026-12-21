"""What other modules do with streams: store parsed ones, export them for a profile archive, restore them, read GPS."""

import uuid
from datetime import UTC, datetime

import pydantic
import pytest
import sqlalchemy as sa

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_streams.constants as stream_constants
import modules.activities.activity_streams.contracts as stream_contracts
import modules.activities.activity_streams.crud as streams_crud
import modules.activities.activity_streams.integration_service as streams_integration
import modules.activities.activity_streams.models as streams_models
from tests._factories.activities import TRIATHLON_LEGS, make_activity, make_multisport, make_samples, make_stream
from tests._factories.users import make_user

_HR = stream_constants.STREAM_TYPE_HR
_MAP = stream_constants.STREAM_TYPE_MAP
_TYPE = activity_constants.ActivityType


def _line(activity_type, *points):
    return stream_contracts.RouteLine(activity_type=activity_type, points=tuple(points))


@pytest.fixture
def activity(db):
    return make_activity(db, make_user(db).id)


def _old_map(db, activity, points):
    make_stream(
        db,
        activity,
        _MAP,
        [{"time": f"2025-03-10T08:00:{i:02d}", "lat": lat, "lon": lon} for i, (lat, lon) in enumerate(points)],
    )


class TestProfileArchive:
    def test_the_export_lists_the_samples_of_the_given_activities_only(self, db, activity):
        other = make_activity(db, make_user(db).id)
        make_samples(db, activity, [0, 1000], heart_rate=[100.0, 110.0])
        make_samples(db, other, [0], heart_rate=[2.0])

        exported = streams_integration.profile_contributor().export([activity.id], db)

        assert [(r.activity_id, r.offsets_ms, r.heart_rate, r.power) for r in exported] == [
            (activity.id, [0, 1000], [100.0, 110.0], None)
        ]

    def test_the_export_converts_the_old_streams_of_an_activity_the_reprocess_has_not_reached(self, db, activity):
        make_stream(
            db, activity, _HR, [{"time": "2025-03-10T08:00:00", "hr": 120}, {"time": "2025-03-10T08:00:03", "hr": 121}]
        )

        [exported] = streams_integration.profile_contributor().export([activity.id], db)

        assert (exported.offsets_ms, exported.heart_rate) == ([0, 3000], [120.0, 121.0])

    def test_an_activity_with_neither_samples_nor_streams_is_not_exported(self, db, activity):
        assert streams_integration.profile_contributor().export([activity.id], db) == []

    def test_restore_re_keys_the_archived_samples_and_skips_other_activities(self, db, activity):
        archived_id = uuid.uuid4()
        records = [
            {"activity_id": str(archived_id), "offsets_ms": [0, 500], "speed": [2.0, None]},
            {"activity_id": str(uuid.uuid4()), "offsets_ms": [0]},
        ]

        restored = streams_integration.profile_contributor().restore(records, archived_id, activity, db)

        stored = streams_crud.get_activity_samples(activity.id, db)
        assert restored == 1
        assert stored is not None
        assert (stored.offsets_ms, stored.speed) == ([0, 500], [2.0, None])

    def test_nothing_matching_is_restored_as_zero(self, db, activity):
        records = [{"activity_id": str(uuid.uuid4()), "offsets_ms": [0]}]

        assert streams_integration.profile_contributor().restore(records, uuid.uuid4(), activity, db) == 0
        assert streams_crud.get_activity_samples(activity.id, db) is None

    def test_an_archived_record_with_an_unknown_field_is_refused(self, db, activity):
        archived_id = uuid.uuid4()
        record = {"activity_id": str(archived_id), "offsets_ms": [0], "bogus": 1}

        with pytest.raises(pydantic.ValidationError):
            streams_integration.profile_contributor().restore([record], archived_id, activity, db)

    def test_an_old_archive_of_streams_restores_as_samples_and_stored_zones_are_dropped(self, db, activity):
        archived_id = uuid.uuid4()
        records = [
            {
                "id": str(uuid.uuid4()),
                "activity_id": str(archived_id),
                "stream_type": _HR,
                "stream_waypoints": [{"time": "2025-03-10T08:00:00", "hr": 1}],
                "strava_activity_stream_id": 9,
                "zone_percentages": {"hr": {}},
            },
            {"activity_id": str(uuid.uuid4()), "stream_type": _HR, "stream_waypoints": []},
        ]

        restored = streams_integration.legacy_profile_contributor().restore(records, archived_id, activity, db)

        stored = streams_crud.get_activity_samples(activity.id, db)
        assert restored == 1
        assert stored is not None
        assert (stored.offsets_ms, stored.heart_rate) == ([0], [1.0])
        assert streams_crud.get_activity_streams(activity.id, db) == []

    def test_restored_samples_give_the_activity_its_start_point_and_make_it_a_thumbnail_candidate(self, db, activity):
        archived_id = uuid.uuid4()
        records = [
            {
                "activity_id": str(archived_id),
                "offsets_ms": [0, 500, 1000],
                "latitude": [None, 38.7, 38.8],
                "longitude": [None, -9.1, -9.2],
            }
        ]

        streams_integration.profile_contributor().restore(records, archived_id, activity, db)

        assert activity_integration.get_activity_start_point(activity.id, db) == (38.7, -9.1)
        candidates = activity_integration.list_activities_without_thumbnail(db, due_at=datetime.now(UTC))
        assert activity.id in {candidate.id for candidate in candidates}

    def test_restored_samples_without_a_position_leave_the_start_point_empty(self, db, activity):
        archived_id = uuid.uuid4()
        records = [{"activity_id": str(archived_id), "offsets_ms": [0], "heart_rate": [100.0]}]

        streams_integration.profile_contributor().restore(records, archived_id, activity, db)

        assert activity_integration.get_activity_start_point(activity.id, db) is None

    def test_restored_old_streams_give_the_activity_its_start_point(self, db, activity):
        archived_id = uuid.uuid4()
        records = [
            {
                "activity_id": str(archived_id),
                "stream_type": _MAP,
                "stream_waypoints": [
                    {"time": "2025-03-10T08:00:00", "lat": 38.7, "lon": -9.1},
                    {"time": "2025-03-10T08:00:01", "lat": 38.8, "lon": -9.2},
                ],
            }
        ]

        streams_integration.legacy_profile_contributor().restore(records, archived_id, activity, db)

        assert activity_integration.get_activity_start_point(activity.id, db) == (38.7, -9.1)
        candidates = activity_integration.list_activities_without_thumbnail(db, due_at=datetime.now(UTC))
        assert activity.id in {candidate.id for candidate in candidates}

    def test_an_old_archived_stream_with_an_unknown_field_is_refused(self, db, activity):
        archived_id = uuid.uuid4()
        record = {"activity_id": str(archived_id), "stream_type": _HR, "stream_waypoints": [], "bogus": 1}

        with pytest.raises(pydantic.ValidationError):
            streams_integration.legacy_profile_contributor().restore([record], archived_id, activity, db)


class TestRoutesFromOldStreams:
    def test_an_activity_with_samples_has_its_route_from_them(self, db, activity):
        make_samples(db, activity, [0, 1000], latitude=[1.0, 2.0], longitude=[3.0, 4.0])

        found = streams_integration.get_routes_for_reprocess([activity.id, uuid.uuid4()], db)

        assert found == {activity.id: [_line(_TYPE.RUN, (1.0, 3.0), (2.0, 4.0))]}

    def test_an_activity_without_samples_has_its_route_from_its_old_map_stream(self, db, activity):
        _old_map(db, activity, [(1.0, 2.0), (1.5, 2.5)])

        assert streams_integration.get_routes_for_reprocess([activity.id], db) == {
            activity.id: [_line(_TYPE.RUN, (1.0, 2.0), (1.5, 2.5))]
        }

    def test_the_route_before_and_after_a_reprocess_that_changes_nothing_is_the_same(self, db, activity):
        _old_map(db, activity, [(1.0, 2.0), (1.5, 2.5)])
        before = streams_integration.get_routes_for_reprocess([activity.id], db)
        make_samples(db, activity, [0, 1000], latitude=[1.0, 1.5], longitude=[2.0, 2.5])
        streams_crud.delete_activity_streams(activity.id, db)

        assert streams_integration.get_routes_for_reprocess([activity.id], db) == before

    def test_a_multisport_activity_has_one_line_per_leg_old_and_new_in_start_order(self, db, activity):
        parent, legs = make_multisport(db, activity.user_id)
        _old_map(db, legs[0], [(1.0, 1.0), (1.5, 1.5)])
        make_samples(db, legs[2], [0], latitude=[3.0], longitude=[3.0])

        found = streams_integration.get_routes_for_reprocess([parent.id], db)

        assert found == {
            parent.id: [_line(_TYPE.OPEN_WATER_SWIMMING, (1.0, 1.0), (1.5, 1.5)), _line(_TYPE.RIDE, (3.0, 3.0))]
        }

    def test_no_activities_have_no_routes(self, db):
        assert streams_integration.get_routes_for_reprocess([], db) == {}


class TestRoutesFromSamples:
    def test_the_positioned_samples_of_several_activities_are_read_in_order_and_one_without_samples_is_absent(
        self, db, activity
    ):
        make_samples(db, activity, [0, 1000, 2000], latitude=[1.0, None, 2.0], longitude=[3.0, None, 4.0])

        found = streams_integration.get_routes_for_activities([activity.id, uuid.uuid4()], db)

        assert found == {activity.id: [_line(_TYPE.RUN, (1.0, 3.0), (2.0, 4.0))]}

    def test_samples_without_a_position_have_no_route(self, db, activity):
        make_samples(db, activity, [0, 1000], heart_rate=[120.0, 121.0])

        assert streams_integration.get_routes_for_activities([activity.id], db) == {}

    def test_a_multisport_activity_has_one_line_per_leg_in_its_sport_and_start_order_and_a_leg_its_own(
        self, db, activity
    ):
        parent, legs = make_multisport(db, activity.user_id)
        make_samples(db, legs[4], [0], latitude=[5.0], longitude=[5.0])
        make_samples(db, legs[0], [0, 1000], latitude=[1.0, 1.5], longitude=[1.0, 1.5])
        make_samples(db, legs[2], [0], latitude=[3.0], longitude=[3.0])

        found = streams_integration.get_routes_for_activities([parent.id, legs[4].id], db)

        assert found == {
            parent.id: [
                _line(_TYPE.OPEN_WATER_SWIMMING, (1.0, 1.0), (1.5, 1.5)),
                _line(_TYPE.RIDE, (3.0, 3.0)),
                _line(_TYPE.RUN, (5.0, 5.0)),
            ],
            legs[4].id: [_line(_TYPE.RUN, (5.0, 5.0))],
        }

    def test_a_multisport_route_leaves_out_a_leg_that_is_live_strava_data_whose_own_route_stays(self, db, activity):
        # The parent's thumbnail is shown to whoever may see the parent; a live Strava leg is its owner's only.
        legs_with_strava = [*TRIATHLON_LEGS[:2], {**TRIATHLON_LEGS[2], "strava_activity_id": 987654321}]
        parent, legs = make_multisport(db, activity.user_id, legs=legs_with_strava)
        make_samples(db, legs[0], [0], latitude=[1.0], longitude=[1.0])
        make_samples(db, legs[2], [0], latitude=[3.0], longitude=[3.0])

        found = streams_integration.get_routes_for_activities([parent.id, legs[2].id], db)
        before_reprocess = streams_integration.get_routes_for_reprocess([parent.id], db)

        assert found == {
            parent.id: [_line(_TYPE.OPEN_WATER_SWIMMING, (1.0, 1.0))],
            legs[2].id: [_line(_TYPE.RIDE, (3.0, 3.0))],
        }
        assert before_reprocess == {parent.id: [_line(_TYPE.OPEN_WATER_SWIMMING, (1.0, 1.0))]}

    def test_a_multisport_activity_whose_legs_have_no_position_has_no_route(self, db, activity):
        parent, _legs = make_multisport(db, activity.user_id)

        assert streams_integration.get_routes_for_activities([parent.id], db) == {}

    def test_no_activities_have_no_routes(self, db):
        assert streams_integration.get_routes_for_activities([], db) == {}


def _track(db, activity_id):
    """The row of an activity's heatmap track at the highest grid zoom, which every track has, or ``None``."""
    return db.scalar(
        sa.select(streams_models.ActivityHeatmapTrack).where(
            streams_models.ActivityHeatmapTrack.activity_id == activity_id,
            streams_models.ActivityHeatmapTrack.zoom == stream_constants.HEATMAP_MAX_GRID_ZOOM,
        )
    )


#: A route of 200 m northwards from Lisbon, a sample every 20 m.
_ROUTE_LATITUDES = [38.7 + i * 20 / 111_195 for i in range(11)]
_ROUTE_LONGITUDES = [-9.1] * 11


class TestHeatmapTrackIsStoredWithTheSamples:
    def test_ingested_samples_with_positions_store_their_track(self, db, activity):
        samples = stream_contracts.ParsedSamples(
            offsets_ms=[i * 1000 for i in range(11)], latitude=_ROUTE_LATITUDES, longitude=_ROUTE_LONGITUDES
        )

        streams_integration.samples_ingestion_contributor().persist(samples, activity, db)

        track = _track(db, activity.id)
        assert track is not None
        assert len(track.cell_x) >= 10
        assert track.min_y < track.max_y

    def test_ingested_samples_without_positions_store_no_track(self, db, activity):
        samples = stream_contracts.ParsedSamples(offsets_ms=[0, 1000], heart_rate=[100.0, 110.0])

        streams_integration.samples_ingestion_contributor().persist(samples, activity, db)

        assert _track(db, activity.id) is None

    def test_samples_with_a_single_position_store_an_empty_marker_track(self, db, activity):
        samples = stream_contracts.ParsedSamples(offsets_ms=[0, 1000], latitude=[38.7, None], longitude=[-9.1, None])

        streams_integration.samples_ingestion_contributor().persist(samples, activity, db)

        track = _track(db, activity.id)
        assert track is not None
        assert (track.cell_x, track.cell_y, track.min_x) == ([], [], None)

    def test_restored_samples_store_their_track(self, db, activity):
        archived_id = uuid.uuid4()
        records = [
            {
                "activity_id": str(archived_id),
                "offsets_ms": [i * 1000 for i in range(11)],
                "latitude": _ROUTE_LATITUDES,
                "longitude": _ROUTE_LONGITUDES,
            }
        ]

        streams_integration.profile_contributor().restore(records, archived_id, activity, db)

        assert _track(db, activity.id) is not None

    def test_restored_old_streams_store_their_track(self, db, activity):
        archived_id = uuid.uuid4()
        records = [
            {
                "activity_id": str(archived_id),
                "stream_type": _MAP,
                "stream_waypoints": [
                    {"time": f"2025-03-10T08:00:{i:02d}", "lat": lat, "lon": lon}
                    for i, (lat, lon) in enumerate(zip(_ROUTE_LATITUDES, _ROUTE_LONGITUDES, strict=True))
                ],
            }
        ]

        streams_integration.legacy_profile_contributor().restore(records, archived_id, activity, db)

        assert _track(db, activity.id) is not None

    def test_converted_old_streams_store_their_track(self, db, activity):
        _old_map(db, activity, list(zip(_ROUTE_LATITUDES, _ROUTE_LONGITUDES, strict=True)))

        assert streams_integration.convert_legacy_streams(activity.id, db) is True

        assert _track(db, activity.id) is not None

    def test_clearing_the_samples_deletes_the_track(self, db, activity):
        make_samples(
            db, activity, [i * 1000 for i in range(11)], latitude=_ROUTE_LATITUDES, longitude=_ROUTE_LONGITUDES
        )

        streams_integration.samples_ingestion_contributor().clear(activity.id, db)
        db.expire_all()

        assert _track(db, activity.id) is None


class TestTrainingEffort:
    def test_it_reads_the_effort_of_the_activitys_samples(self, db, activity):
        make_samples(db, activity, [0, 1000, 2000], heart_rate=[150.0, 150.0, 150.0], speed=[3.0, 3.0, 3.0])

        effort = streams_integration.training_effort_of(activity, db)

        assert effort is not None
        assert (effort.hr_min_bpm, effort.hr_seconds) == (150, (2.0,))
        assert effort.graded_speed == pytest.approx(3.0)

    @pytest.mark.parametrize(("activity_type", "counted"), [(_TYPE.RUN, True), (_TYPE.RIDE, False)])
    def test_the_moving_seconds_at_each_heart_rate_count_on_foot_only(self, db, activity_type, counted):
        activity = make_activity(db, make_user(db).id, activity_type=activity_type.stored)
        make_samples(db, activity, [0, 1000, 2000], heart_rate=[150.0, 150.0, 150.0], speed=[3.0, 3.0, 3.0])

        effort = streams_integration.training_effort_of(activity, db)

        assert effort is not None
        assert (effort.hr_moving_seconds is not None) is counted

    @pytest.mark.parametrize(("activity_type", "highest"), [(_TYPE.RUN, 145), (_TYPE.RIDE, 185)])
    def test_a_high_start_at_an_unchanged_speed_is_left_out_on_foot_only(self, db, activity_type, highest):
        activity = make_activity(db, make_user(db).id, activity_type=activity_type.stored)
        heart_rate = [185.0] * 30 + [145.0] * 330
        make_samples(db, activity, [i * 5000 for i in range(360)], heart_rate=heart_rate, speed=[3.0] * 360)

        effort = streams_integration.training_effort_of(activity, db)

        assert effort is not None and effort.hr_min_bpm is not None and effort.hr_seconds is not None
        assert effort.hr_min_bpm + len(effort.hr_seconds) - 1 == highest

    def test_there_is_none_without_samples(self, db, activity):
        assert streams_integration.training_effort_of(activity, db) is None

    def test_the_effort_is_empty_when_the_samples_hold_neither_heart_rate_time_nor_speed(self, db, activity):
        make_samples(db, activity, [0, 1000], power=[100.0, 100.0])

        effort = streams_integration.training_effort_of(activity, db)

        assert effort is not None
        assert (effort.hr_min_bpm, effort.hr_seconds, effort.graded_speed) == (None, None, None)

    def test_the_old_streams_of_an_unconverted_activity_are_read(self, db, activity):
        make_stream(
            db,
            activity,
            _HR,
            [{"time": "2025-03-10T08:00:00", "hr": 120}, {"time": "2025-03-10T08:00:03", "hr": 121}],
        )

        effort = streams_integration.training_effort_of(activity, db)

        assert effort is not None
        assert effort.hr_min_bpm == 120


class TestActivitiesWithSamples:
    def _stored(self, db, count):
        user = make_user(db)
        activities = [make_activity(db, user.id) for _ in range(count)]
        for activity in activities[1:]:
            make_samples(db, activity, [0], heart_rate=[100.0])
        db.flush()
        return sorted(activity.id for activity in activities[1:])

    def test_it_lists_the_activities_that_have_samples_with_their_stamps_in_id_order(self, db):
        ids = self._stored(db, 4)

        pairs = streams_integration.list_samples_stamps(db)

        assert [activity_id for activity_id, _ in pairs] == ids
        assert all(stored_at is not None for _, stored_at in pairs)
        assert dict(pairs) == {
            activity_id: db.scalar(
                sa.select(streams_models.ActivitySamples.stored_at).where(
                    streams_models.ActivitySamples.activity_id == activity_id
                )
            )
            for activity_id in ids
        }

    def test_it_pages_after_an_id(self, db):
        ids = self._stored(db, 4)

        assert [a for a, _ in streams_integration.list_samples_stamps(db, limit=2)] == ids[:2]
        assert [a for a, _ in streams_integration.list_samples_stamps(db, after_id=ids[0], limit=2)] == ids[1:]
        assert streams_integration.list_samples_stamps(db, after_id=ids[-1]) == []

    def test_it_counts_them_after_an_id(self, db):
        ids = self._stored(db, 4)

        assert streams_integration.count_activities_with_samples(db) == 3
        assert streams_integration.count_activities_with_samples(db, after_id=ids[0]) == 2
        assert streams_integration.count_activities_with_samples(db, after_id=ids[-1]) == 0


class TestSamplesStamp:
    def _stored_at(self, db, activity):
        return streams_crud.get_samples_stored_at(activity.id, db)

    def test_stored_samples_carry_the_time_they_were_written(self, db, activity):
        before = db.scalar(sa.func.clock_timestamp())

        make_samples(db, activity, [0, 1000], heart_rate=[100.0, 100.0])

        stored_at = self._stored_at(db, activity)
        assert stored_at is not None
        assert before <= stored_at <= db.scalar(sa.func.clock_timestamp())

    def test_replacing_the_samples_moves_the_stamp_forward(self, db, activity):
        make_samples(db, activity, [0, 1000], heart_rate=[100.0, 100.0])
        first = self._stored_at(db, activity)

        streams_integration.samples_ingestion_contributor().clear(activity.id, db)
        make_samples(db, activity, [0, 1000], heart_rate=[120.0, 120.0])

        replaced = self._stored_at(db, activity)
        assert first is not None and replaced is not None
        assert replaced > first

    def test_an_activity_without_samples_has_no_stamp(self, db, activity):
        assert self._stored_at(db, activity) is None

    def test_the_effort_carries_the_stamp_of_the_samples_it_was_computed_from(self, db, activity):
        make_samples(db, activity, [0, 1000, 2000], heart_rate=[150.0, 150.0, 150.0])

        effort = streams_integration.training_effort_of(activity, db)

        assert effort is not None
        assert effort.samples_stored_at == self._stored_at(db, activity)

    def test_the_effort_of_converted_old_streams_has_no_stamp(self, db, activity):
        make_stream(
            db,
            activity,
            _HR,
            [{"time": "2025-03-10T08:00:00", "hr": 120}, {"time": "2025-03-10T08:00:03", "hr": 121}],
        )

        effort = streams_integration.training_effort_of(activity, db)

        assert effort is not None
        assert effort.samples_stored_at is None


class TestGetPeaks:
    def test_the_peaks_are_returned_by_activity_and_an_activity_without_samples_is_absent(self, db, activity):
        without = make_activity(db, activity.user_id)
        make_samples(db, activity, list(range(0, 11000, 1000)), heart_rate=[150.0] * 11)

        found = streams_integration.get_peaks([activity.id, without.id], db)

        assert found == {activity.id: stream_contracts.ActivityPeaks(150.0, None, None, None, None, None)}

    def test_no_activities_give_no_peaks(self, db):
        assert streams_integration.get_peaks([], db) == {}
