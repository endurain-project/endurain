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
from tests._factories.activities import (
    TRIATHLON_LEGS,
    make_activity,
    make_multisport,
    make_samples,
    set_activity_trim_window,
)
from tests._factories.users import make_user

_TYPE = activity_constants.ActivityType


def _line(activity_type, *points):
    return stream_contracts.RouteLine(activity_type=activity_type, points=tuple(points))


@pytest.fixture
def activity(db):
    return make_activity(db, make_user(db).id)


class TestProfileArchive:
    def test_the_export_lists_the_samples_of_the_given_activities_only(self, db, activity):
        other = make_activity(db, make_user(db).id)
        make_samples(db, activity, [0, 1000], heart_rate=[100.0, 110.0])
        make_samples(db, other, [0], heart_rate=[2.0])

        exported = streams_integration.profile_contributor().export([activity.id], db)

        assert [(r.activity_id, r.offsets_ms, r.heart_rate, r.power) for r in exported] == [
            (activity.id, [0, 1000], [100.0, 110.0], None)
        ]

    def test_an_activity_without_samples_is_not_exported(self, db, activity):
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

        assert found == {
            parent.id: [_line(_TYPE.OPEN_WATER_SWIMMING, (1.0, 1.0))],
            legs[2].id: [_line(_TYPE.RIDE, (3.0, 3.0))],
        }

    def test_a_multisport_activity_whose_legs_have_no_position_has_no_route(self, db, activity):
        parent, _legs = make_multisport(db, activity.user_id)

        assert streams_integration.get_routes_for_activities([parent.id], db) == {}

    def test_a_trimmed_activity_has_the_route_of_the_stretch_it_keeps(self, db, activity):
        make_samples(db, activity, [0, 1000, 2000, 3000], latitude=[1.0, 2.0, 3.0, 4.0], longitude=[1.0, 2.0, 3.0, 4.0])
        set_activity_trim_window(db, activity.id, 1000, 2000)

        found = streams_integration.get_routes_for_activities([activity.id], db)

        # The stored samples are the whole recording; the activity a thumbnail is drawn for is the kept stretch.
        assert found == {activity.id: [_line(_TYPE.RUN, (2.0, 2.0), (3.0, 3.0))]}

    def test_a_trimmed_activity_whose_kept_stretch_has_no_position_has_no_route(self, db, activity):
        make_samples(db, activity, [0, 1000], latitude=[1.0, None], longitude=[1.0, None])
        set_activity_trim_window(db, activity.id, 1000, 1000)

        assert streams_integration.get_routes_for_activities([activity.id], db) == {}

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

    def test_clearing_the_samples_deletes_the_track(self, db, activity):
        make_samples(
            db, activity, [i * 1000 for i in range(11)], latitude=_ROUTE_LATITUDES, longitude=_ROUTE_LONGITUDES
        )

        streams_integration.samples_ingestion_contributor().clear(activity.id, db)
        db.expire_all()

        assert _track(db, activity.id) is None


class TestTrainingEffort:
    def test_it_reads_the_effort_of_the_activitys_samples(self, db, activity):
        offsets = [second * 1000 for second in range(61)]
        make_samples(db, activity, offsets, heart_rate=[150.0] * 61, speed=[3.0] * 61)

        effort = streams_integration.training_effort_of(activity, db)

        assert effort is not None
        assert (effort.hr_min_bpm, effort.hr_seconds) == (150, (60.0,))
        assert (effort.normalized_graded_speed, effort.moving_seconds) == (pytest.approx(3.0), pytest.approx(60.0))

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

    def test_the_effort_reads_only_the_kept_samples(self, db, activity):
        make_samples(
            db,
            activity,
            [second * 5000 for second in range(13)],
            heart_rate=[100.0] * 6 + [150.0] * 7,
        )
        set_activity_trim_window(db, activity.id, 30000, 60000)
        db.commit()
        activity = activity_integration.get_activity(activity.id, db)
        assert activity is not None

        effort = streams_integration.training_effort_of(activity, db)

        assert effort is not None
        assert effort.hr_min_bpm == 150
        assert effort.hr_seconds == (30.0,)
        assert effort.recorded_seconds == 30.0
        assert effort.trim_window == (30_000, 60_000)

    def test_an_untrimmed_effort_records_no_trim_window(self, db, activity):
        make_samples(db, activity, [0, 1000], heart_rate=[150.0, 150.0])

        effort = streams_integration.training_effort_of(activity, db)

        assert effort is not None
        assert effort.trim_window is None

    def test_there_is_none_without_samples(self, db, activity):
        assert streams_integration.training_effort_of(activity, db) is None

    def test_the_effort_is_empty_when_the_samples_hold_neither_heart_rate_time_nor_speed(self, db, activity):
        make_samples(db, activity, [0, 1000], power=[100.0, 100.0])

        effort = streams_integration.training_effort_of(activity, db)

        assert effort is not None
        assert (effort.hr_min_bpm, effort.hr_seconds, effort.normalized_graded_speed) == (None, None, None)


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


class TestRetainedStartOffsets:
    def test_it_reads_only_offsets_for_trimmed_activities(self, db, activity):
        make_samples(db, activity, [0, 30_000, 60_000, 90_000], heart_rate=[100.0] * 4)
        set_activity_trim_window(db, activity.id, 29_000, 89_000)
        selected_columns = []

        def capture_sample_columns(_conn, cursor, statement, _parameters, _context, _executemany):
            if "FROM activity_samples" in statement:
                selected_columns.append(tuple(column[0] for column in cursor.description))

        sa.event.listen(db.get_bind(), "after_cursor_execute", capture_sample_columns)
        try:
            assert streams_integration.retained_start_offsets([activity.id], db) == {activity.id: 30_000}
        finally:
            sa.event.remove(db.get_bind(), "after_cursor_execute", capture_sample_columns)

        assert selected_columns == [("activity_id", "first_retained_offset_ms")]

    def test_it_omits_activities_without_a_retained_sample(self, db, activity):
        make_samples(db, activity, [0, 30_000])
        set_activity_trim_window(db, activity.id, 40_000, 50_000)
        without_samples = make_activity(db, activity.user_id)
        set_activity_trim_window(db, without_samples.id, 0, 1000)
        untrimmed = make_activity(db, activity.user_id)

        assert streams_integration.retained_start_offsets([activity.id, without_samples.id, untrimmed.id], db) == {}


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


class TestGetPeaks:
    def test_the_peaks_are_returned_by_activity_and_an_activity_without_samples_is_absent(self, db, activity):
        without = make_activity(db, activity.user_id)
        make_samples(db, activity, list(range(0, 11000, 1000)), heart_rate=[150.0] * 11)

        found = streams_integration.get_peaks([activity.id, without.id], db)

        assert found == {activity.id: stream_contracts.ActivityPeaks(150.0, None, None, None, None, None)}

    def test_the_peaks_read_only_the_kept_samples(self, db, activity, monkeypatch):
        make_samples(
            db,
            activity,
            list(range(0, 11000, 1000)),
            heart_rate=[100.0] + [150.0] * 5 + [190.0] * 5,
        )
        set_activity_trim_window(db, activity.id, 1000, 6000)
        samples = streams_crud.get_activity_samples(activity.id, db)
        assert samples is not None
        streams_integration.rebuild_derived_samples(activity.id, samples, (1000, 6000), db)
        db.commit()

        def full_samples_must_not_be_loaded(*_args):
            raise AssertionError("Stored peaks should not require loading the complete recording")

        monkeypatch.setattr(streams_crud, "get_activity_samples", full_samples_must_not_be_loaded)

        found = streams_integration.get_peaks([activity.id], db)

        assert found == {activity.id: stream_contracts.ActivityPeaks(150.0, None, None, None, None, None)}

    def test_no_activities_give_no_peaks(self, db):
        assert streams_integration.get_peaks([], db) == {}


class TestOutlineRoutes:
    """How far a route reaches and where one moment of it was, read without the samples."""

    def test_a_route_is_reduced_to_its_ends_and_the_box_around_it(self, db, activity):
        make_samples(
            db,
            activity,
            [0, 1000, 2000, 3000, 4000],
            latitude=[None, 1.0, 5.0, 2.0, None],
            longitude=[None, 3.0, 4.0, -7.0, None],
        )

        found = streams_integration.outline_routes({activity.id: (activity.id, 2000)}, db)

        assert found == {
            activity.id: stream_contracts.RouteOutline(
                lines=(_line(_TYPE.RUN, (1.0, 3.0), (1.0, -7.0), (5.0, 4.0), (2.0, -7.0)),), point=(5.0, 4.0)
            )
        }

    @pytest.mark.parametrize(
        ("offset_ms", "latitude"), [(-500, 1.0), (0, 1.0), (1400, 2.0), (4900, 2.0), (5100, 3.0), (90_000, 3.0)]
    )
    def test_the_point_is_the_closest_sample_that_has_a_position(self, db, activity, offset_ms, latitude):
        make_samples(
            db, activity, [0, 1000, 5000, 9000], latitude=[1.0, 2.0, None, 3.0], longitude=[1.0, 2.0, None, 3.0]
        )

        found = streams_integration.outline_routes({activity.id: (activity.id, offset_ms)}, db)

        assert found[activity.id].point == (latitude, latitude)

    def test_the_moment_of_a_leg_is_outlined_on_the_whole_multisport_route(self, db, activity):
        parent, legs = make_multisport(db, activity.user_id)
        make_samples(db, legs[0], [0], latitude=[1.0], longitude=[1.0])
        make_samples(db, legs[2], [0, 1000], latitude=[3.0, 4.0], longitude=[3.0, 4.0])

        found = streams_integration.outline_routes({parent.id: (legs[2].id, 1000)}, db)

        assert found == {
            parent.id: stream_contracts.RouteOutline(
                lines=(
                    _line(_TYPE.OPEN_WATER_SWIMMING, (1.0, 1.0)),
                    _line(_TYPE.RIDE, (3.0, 3.0), (3.0, 3.0), (4.0, 4.0), (4.0, 4.0)),
                ),
                point=(4.0, 4.0),
            )
        }

    def test_a_leg_the_route_leaves_out_and_an_activity_without_positions_are_absent(self, db, activity):
        legs_with_strava = [*TRIATHLON_LEGS[:2], {**TRIATHLON_LEGS[2], "strava_activity_id": 987654321}]
        parent, legs = make_multisport(db, activity.user_id, legs=legs_with_strava)
        make_samples(db, legs[0], [0], latitude=[1.0], longitude=[1.0])
        make_samples(db, legs[2], [0], latitude=[3.0], longitude=[3.0])
        make_samples(db, activity, [0], heart_rate=[120.0])

        moments = {parent.id: (legs[2].id, 0), activity.id: (activity.id, 0)}

        assert streams_integration.outline_routes(moments, db) == {}
        assert streams_integration.outline_routes({}, db) == {}
