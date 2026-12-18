"""Streams are stored as the parsers hand them over and read back unchanged, on the real database."""

import warnings
from dataclasses import asdict

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

import modules.activities.activity.models as activity_models
import modules.activities.activity_streams.constants as stream_constants
import modules.activities.activity_streams.contracts as stream_contracts
import modules.activities.activity_streams.crud as streams_crud
import modules.activities.activity_streams.heatmap as heatmap
import modules.activities.activity_streams.models as stream_models
import modules.activities.activity_streams.serializers as streams_serializers
from tests._factories.activities import make_activity, make_samples, make_stream
from tests._factories.users import make_user

_HR = stream_constants.STREAM_TYPE_HR
_MAP = stream_constants.STREAM_TYPE_MAP


@pytest.fixture
def activity(db):
    return make_activity(db, make_user(db).id)


class TestStoredBeforeTheSamples:
    def test_a_stream_keeps_its_samples_in_order_with_their_json_types(self, db, activity):
        waypoints = [{"time": "2025-03-10T08:00:01", "hr": 120, "x": None}, {"time": "2025-03-10T08:00:00", "hr": 0.5}]

        stored = make_stream(db, activity, _HR, waypoints)

        assert (stored.activity_id, stored.stream_type, stored.stream_waypoints) == (activity.id, _HR, waypoints)
        assert streams_crud.get_activity_streams(activity.id, db)[0].stream_waypoints == waypoints


class TestRead:
    def test_an_activitys_streams_are_read_and_another_activitys_are_not(self, db, activity):
        other = make_activity(db, make_user(db).id)
        make_stream(db, activity, _HR, [{"hr": 1}])
        make_stream(db, activity, _MAP, [{"lat": 1.0, "lon": 2.0}])
        make_stream(db, other, _HR, [{"hr": 9}])

        streams = streams_crud.get_activity_streams(activity.id, db)

        assert sorted(s.stream_type for s in streams) == [_HR, _MAP]
        assert all(s.activity_id == activity.id for s in streams)

    def test_the_streams_of_an_activity_are_deleted_and_no_other_activitys(self, db, activity):
        other = make_activity(db, make_user(db).id)
        make_stream(db, activity, _HR, [{"hr": 1}])
        make_stream(db, other, _HR, [{"hr": 2}])

        streams_crud.delete_activity_streams(activity.id, db)

        assert streams_crud.get_activity_streams(activity.id, db) == []
        assert len(streams_crud.get_activity_streams(other.id, db)) == 1


class TestSamples:
    def test_a_round_trip_keeps_null_channels_null_elements_and_signed_sub_second_offsets(self, db, activity):
        make_samples(
            db,
            activity,
            [-1500, 0, 250],
            heart_rate=[120.0, None, 130.0],
            latitude=[38.5, None, 38.6],
            longitude=[-9.1, None, -9.2],
        )
        db.expire_all()

        stored = streams_crud.get_activity_samples(activity.id, db)

        assert stored.offsets_ms == [-1500, 0, 250]
        assert stored.heart_rate == [120.0, None, 130.0]
        assert (stored.latitude, stored.longitude) == ([38.5, None, 38.6], [-9.1, None, -9.2])
        assert (stored.power, stored.speed, stored.elevation, stored.cadence, stored.temperature) == (None,) * 5

    def test_a_channel_mixing_whole_numbers_and_decimals_is_stored(self, db, activity):
        make_samples(db, activity, [0, 1000, 2000], heart_rate=[140, None, 141.5], cadence=[85, 86, 87])

        stored = streams_crud.get_activity_samples(activity.id, db)

        assert stored is not None
        assert (stored.heart_rate, stored.cadence) == ([140, None, 141.5], [85, 86, 87])

    def test_an_activity_without_samples_reads_none(self, db, activity):
        assert streams_crud.get_activity_samples(activity.id, db) is None

    def test_a_second_create_for_the_activity_is_refused_by_the_primary_key(self, db, activity):
        make_samples(db, activity, [0])

        with pytest.raises(IntegrityError, match="activity_samples_pkey"):
            make_samples(db, activity, [1])

    def test_the_batch_get_returns_the_samples_by_activity_in_one_query(self, db, activity):
        other = make_activity(db, activity.user_id)
        without = make_activity(db, activity.user_id)
        make_samples(db, activity, [0, 1], speed=[1.5, 2.5])
        make_samples(db, other, [5])

        found = streams_crud.get_activities_samples([activity.id, other.id, without.id], db)

        assert set(found) == {activity.id, other.id}
        assert found[activity.id].speed == [1.5, 2.5]
        assert streams_crud.get_activities_samples([], db) == {}

    def test_delete_removes_only_that_activitys_samples(self, db, activity):
        other = make_activity(db, activity.user_id)
        make_samples(db, activity, [0])
        make_samples(db, other, [0])

        streams_crud.delete_activity_samples(activity.id, db)

        assert streams_crud.get_activity_samples(activity.id, db) is None
        assert streams_crud.get_activity_samples(other.id, db) is not None

    def test_deleting_the_activity_cascades_to_its_samples(self, db, activity):
        make_samples(db, activity, [0])
        db.expire_all()

        db.execute(sa.text("DELETE FROM activities WHERE id = :id"), {"id": activity.id})

        assert db.scalar(sa.text("SELECT count(*) FROM activity_samples")) == 0

    def test_the_database_rejects_a_channel_of_another_length(self, db, activity):
        with pytest.raises(IntegrityError, match="ck_activity_samples_power_len"):
            db.execute(
                sa.text("INSERT INTO activity_samples (activity_id, offsets_ms, power) VALUES (:id, '{1,2}', '{1}')"),
                {"id": activity.id},
            )

    def test_the_database_rejects_a_lone_latitude(self, db, activity):
        with pytest.raises(IntegrityError, match="ck_activity_samples_lat_lon_together"):
            db.execute(
                sa.text(
                    "INSERT INTO activity_samples (activity_id, offsets_ms, latitude) VALUES (:id, '{1}', '{1.5}')"
                ),
                {"id": activity.id},
            )

    def test_every_array_column_is_stored_with_lz4(self, db):
        rows = db.execute(
            sa.text(
                "SELECT attname, attcompression FROM pg_attribute "
                "WHERE attrelid = 'activity_samples'::regclass AND attnum > 0 AND atttypid IN "
                "(SELECT oid FROM pg_type WHERE typcategory = 'A')"
            )
        ).all()

        assert len(rows) == 10
        assert {compression for _, compression in rows} == {"l"}


class TestParsedSamples:
    def test_a_channel_of_another_length_is_rejected(self):
        with pytest.raises(ValueError, match="heart_rate"):
            stream_contracts.ParsedSamples(offsets_ms=[0, 1], heart_rate=[1.0])

    def test_a_lone_longitude_is_rejected(self):
        with pytest.raises(ValueError, match="latitude and longitude"):
            stream_contracts.ParsedSamples(offsets_ms=[0], longitude=[1.0])


#: About 20 m in degrees of latitude.
_STEP_DEGREES = 20 / 111_195


def _route(db, activity, start_latitude, start_longitude, samples=11):
    """Stage samples along a route northwards, which stores the activity's heatmap track."""
    make_samples(
        db,
        activity,
        [i * 1000 for i in range(samples)],
        latitude=[start_latitude + i * _STEP_DEGREES for i in range(samples)],
        longitude=[start_longitude] * samples,
    )


def _cells(db, activity_ids, zoom):
    """Aggregate the tracks of the whole world into cells at a zoom, as ``{(cell_x, cell_y): count}``."""
    last = 2 ** (zoom + 5) - 1
    cells = streams_crud.aggregate_heatmap_cells(
        activity_ids, zoom=zoom, min_x=0, max_x=last, min_y=0, max_y=last, db=db
    )
    return {(cell.cell_x, cell.cell_y): cell.count for cell in cells}


class TestHeatmapCells:
    def test_two_activities_through_the_same_cell_count_two(self, db, activity):
        other = make_activity(db, activity.user_id)
        _route(db, activity, 45.0, 7.0)
        _route(db, other, 45.0, 7.0)

        cells = _cells(db, [activity.id, other.id], 10)

        assert set(cells.values()) == {2}

    def test_an_activity_passing_a_cell_many_times_counts_once(self, db, activity):
        out_and_back = [45.0 + i * _STEP_DEGREES for i in range(11)]
        latitudes = out_and_back + out_and_back[::-1] + out_and_back
        make_samples(
            db,
            activity,
            [i * 1000 for i in range(len(latitudes))],
            latitude=latitudes,
            longitude=[7.0] * len(latitudes),
        )

        assert set(_cells(db, [activity.id], 16).values()) == {1}

    def test_only_the_given_activities_are_counted(self, db, activity):
        other = make_activity(db, activity.user_id)
        _route(db, activity, 45.0, 7.0)
        _route(db, other, -33.0, 151.0)

        own, others = _cells(db, [activity.id], 10), _cells(db, [other.id], 10)

        assert own and others
        assert not set(own) & set(others)

    def test_cells_outside_the_box_are_not_counted(self, db, activity):
        _route(db, activity, 45.0, 7.0, samples=51)
        x, start_y = heatmap.cell_at(45.0, 7.0, 16)
        # The box holds only the first 100 m of the 1 km route; rows grow southwards.
        _, box_top = heatmap.cell_at(45.0 + 100 / 111_195, 7.0, 16)

        cells = streams_crud.aggregate_heatmap_cells(
            [activity.id], zoom=16, min_x=x, max_x=x, min_y=box_top, max_y=start_y, db=db
        )

        assert sorted(cell.cell_y for cell in cells) == list(range(box_top, start_y + 1))

    def test_an_empty_marker_track_adds_no_cell_and_no_extent(self, db, activity):
        make_samples(db, activity, [0], latitude=[45.0], longitude=[7.0])

        assert _cells(db, [activity.id], 10) == {}
        assert streams_crud.get_heatmap_extent([activity.id], db) is None

    def test_no_activities_give_no_cells_and_no_extent(self, db):
        assert _cells(db, [], 10) == {}
        assert streams_crud.get_heatmap_extent([], db) is None


class TestHeatmapExtent:
    def test_the_extent_holds_every_track(self, db, activity):
        other = make_activity(db, activity.user_id)
        _route(db, activity, 45.0, 7.0)
        _route(db, other, -33.0, 151.0)

        min_x, max_x, min_y, max_y = streams_crud.get_heatmap_extent([activity.id, other.id], db)

        for latitude, longitude in ((45.0, 7.0), (-33.0, 151.0)):
            x, y = heatmap.cell_at(latitude, longitude, stream_constants.HEATMAP_MAX_GRID_ZOOM)
            assert min_x <= x <= max_x
            assert min_y <= y <= max_y


class TestMissingHeatmapTracks:
    def test_samples_with_positions_and_no_track_are_listed_and_counted(self, db, activity):
        listed_before = set(streams_crud.list_activity_ids_missing_heatmap_track(None, 1000, db))
        streams_crud.create_activity_samples(
            activity.id,
            stream_contracts.ParsedSamples(offsets_ms=[0, 1], latitude=[45.0, 45.1], longitude=[7.0, 7.0]),
            db,
        )
        without_gps = make_activity(db, activity.user_id)
        streams_crud.create_activity_samples(
            without_gps.id, stream_contracts.ParsedSamples(offsets_ms=[0], heart_rate=[90.0]), db
        )
        with_track = make_activity(db, activity.user_id)
        _route(db, with_track, 45.0, 7.0)

        listed = set(streams_crud.list_activity_ids_missing_heatmap_track(None, 1000, db)) - listed_before

        assert listed == {activity.id}
        assert streams_crud.count_samples_missing_heatmap_track(db) >= 1

    def test_the_list_pages_after_an_id(self, db, activity):
        streams_crud.create_activity_samples(
            activity.id,
            stream_contracts.ParsedSamples(offsets_ms=[0, 1], latitude=[45.0, 45.1], longitude=[7.0, 7.0]),
            db,
        )

        assert activity.id not in streams_crud.list_activity_ids_missing_heatmap_track(activity.id, 1000, db)

    def test_samples_are_locked_for_their_track_only_while_they_have_none(self, db, activity):
        assert streams_crud.lock_samples_missing_heatmap_track(activity.id, db) is False, "no samples"
        streams_crud.create_activity_samples(
            activity.id,
            stream_contracts.ParsedSamples(offsets_ms=[0, 1], latitude=[45.0, 45.1], longitude=[7.0, 7.0]),
            db,
        )
        assert streams_crud.lock_samples_missing_heatmap_track(activity.id, db) is True

        streams_crud.create_heatmap_track(activity.id, heatmap.build_track([45.0, 45.1], [7.0, 7.0]), db)

        assert streams_crud.lock_samples_missing_heatmap_track(activity.id, db) is False


class TestHeatmapTrackLifecycle:
    def test_deleting_the_activity_deletes_its_track(self, db, activity):
        _route(db, activity, 45.0, 7.0)

        db.execute(sa.delete(activity_models.Activity).where(activity_models.Activity.id == activity.id))
        db.expire_all()

        track = stream_models.ActivityHeatmapTrack
        assert db.scalar(sa.select(sa.func.count()).where(track.activity_id == activity.id)) == 0


def _peaks_row(db, activity_id):
    """The stored peaks row of an activity read from the database, or ``None``."""
    return db.execute(
        sa.select(stream_models.ActivityPeaks).where(stream_models.ActivityPeaks.activity_id == activity_id)
    ).scalar_one_or_none()


def _peaks_count(db, activity_id):
    return db.scalar(sa.select(sa.func.count()).where(stream_models.ActivityPeaks.activity_id == activity_id))


def _forget_peaks(db, activity_id):
    """Delete an activity's peaks row, as samples stored before the table have none."""
    db.execute(sa.delete(stream_models.ActivityPeaks).where(stream_models.ActivityPeaks.activity_id == activity_id))


class TestPeaksAreStoredWithTheSamples:
    def test_storing_samples_stores_their_peaks(self, db, activity):
        make_samples(db, activity, list(range(0, 11000, 1000)), heart_rate=[100.0] * 5 + [160.0] * 6)

        row = _peaks_row(db, activity.id)

        assert row is not None
        assert row.heart_rate_5s == 160.0
        assert (row.heart_rate_20m, row.heart_rate_60m, row.power_20m) == (None, None, None)
        assert (row.normalized_power_60m, row.speed_45m) == (None, None)

    def test_samples_that_hold_no_peak_store_a_row_with_every_column_null(self, db, activity):
        make_samples(db, activity, [0, 1000], elevation=[10.0, 11.0])

        row = _peaks_row(db, activity.id)

        assert row is not None
        assert asdict(streams_serializers.to_activity_peaks(row)) == asdict(
            stream_contracts.ActivityPeaks(None, None, None, None, None, None)
        )

    def test_deleting_the_samples_deletes_their_peaks(self, db, activity):
        other = make_activity(db, activity.user_id)
        make_samples(db, activity, [0, 1000], heart_rate=[100.0, 100.0])
        make_samples(db, other, [0, 1000], heart_rate=[100.0, 100.0])

        streams_crud.delete_activity_samples(activity.id, db)

        assert _peaks_count(db, activity.id) == 0
        assert _peaks_count(db, other.id) == 1

    def test_deleting_the_activity_deletes_its_peaks(self, db, activity):
        make_samples(db, activity, [0, 1000], heart_rate=[100.0, 100.0])

        db.execute(sa.delete(activity_models.Activity).where(activity_models.Activity.id == activity.id))

        assert _peaks_count(db, activity.id) == 0

    def test_samples_stored_again_in_one_session_have_the_peaks_of_the_new_samples(self, db, activity):
        seconds = list(range(0, 11000, 1000))
        make_samples(db, activity, seconds, heart_rate=[100.0] * 11)
        # The session still holds the first row, as it does while a reprocess has read it.
        first = _peaks_row(db, activity.id)
        assert first is not None
        streams_crud.delete_activity_samples(activity.id, db)

        with warnings.catch_warnings():
            warnings.simplefilter("error")
            make_samples(db, activity, seconds, heart_rate=[170.0] * 11)

        assert streams_crud.get_activities_peaks([activity.id], db)[activity.id].heart_rate_5s == 170.0
        db.expire_all()
        assert streams_crud.get_activities_peaks([activity.id], db)[activity.id].heart_rate_5s == 170.0


class TestGetActivitiesPeaks:
    def test_the_peaks_are_returned_by_activity_and_an_activity_without_samples_is_absent(self, db, activity):
        other = make_activity(db, activity.user_id)
        without = make_activity(db, activity.user_id)
        make_samples(db, activity, list(range(0, 11000, 1000)), heart_rate=[150.0] * 11)
        make_samples(db, other, [0, 1000], elevation=[1.0, 2.0])

        found = streams_crud.get_activities_peaks([activity.id, other.id, without.id], db)

        assert found == {
            activity.id: stream_contracts.ActivityPeaks(150.0, None, None, None, None, None),
            other.id: stream_contracts.ActivityPeaks(None, None, None, None, None, None),
        }

    def test_no_activities_give_no_peaks(self, db):
        assert streams_crud.get_activities_peaks([], db) == {}


class TestMissingPeaks:
    def test_samples_without_peaks_are_listed_in_id_order_and_counted(self, db, activity):
        others = [make_activity(db, activity.user_id) for _ in range(2)]
        with_peaks = make_activity(db, activity.user_id)
        for stored in (activity, *others):
            make_samples(db, stored, [0, 1000], heart_rate=[100.0, 100.0])
            _forget_peaks(db, stored.id)
        make_samples(db, with_peaks, [0, 1000], heart_rate=[100.0, 100.0])
        missing = sorted([activity.id, *(other.id for other in others)])

        listed = streams_crud.list_activity_ids_missing_peaks(None, 1000, db)

        assert [stored for stored in listed if stored in missing] == missing
        assert with_peaks.id not in listed
        assert streams_crud.count_samples_missing_peaks(db) == len(listed)

    def test_the_list_pages_after_an_id_and_stops_at_the_limit(self, db, activity):
        others = [make_activity(db, activity.user_id) for _ in range(2)]
        for stored in (activity, *others):
            make_samples(db, stored, [0], elevation=[1.0])
            _forget_peaks(db, stored.id)
        missing = sorted([activity.id, *(other.id for other in others)])

        assert streams_crud.list_activity_ids_missing_peaks(None, 2, db) == missing[:2]
        assert streams_crud.list_activity_ids_missing_peaks(missing[0], 1000, db) == missing[1:]

    def test_samples_are_locked_for_their_peaks_only_while_they_have_none(self, db, activity):
        assert streams_crud.lock_samples_missing_peaks(activity.id, db) is False, "no samples"
        make_samples(db, activity, [0, 1000], heart_rate=[100.0, 100.0])
        assert streams_crud.lock_samples_missing_peaks(activity.id, db) is False, "stored with the samples"
        _forget_peaks(db, activity.id)
        assert streams_crud.lock_samples_missing_peaks(activity.id, db) is True

        streams_crud.create_peaks(activity.id, stream_contracts.ActivityPeaks(100.0, None, None, None, None, None), db)

        assert streams_crud.lock_samples_missing_peaks(activity.id, db) is False
        assert _peaks_row(db, activity.id).heart_rate_5s == 100.0
