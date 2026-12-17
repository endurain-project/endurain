"""The backfills' writes of the heatmap track and the peaks, against what another session does to the same samples."""

import sqlalchemy as sa

import modules.activities.activity_streams.contracts as streams_contracts
import modules.activities.activity_streams.crud as streams_crud
import modules.activities.activity_streams.heatmap as streams_heatmap
import modules.activities.activity_streams.migration_service as streams_migration
import modules.activities.activity_streams.models as streams_models
import modules.activities.activity_streams.peaks as streams_peaks
from tests._factories.activities import make_activity
from tests._factories.users import make_user


def test_samples_cannot_be_deleted_between_reading_them_and_storing_their_track(committed_sessions, monkeypatch):
    with committed_sessions() as db:
        activity_id = make_activity(db, make_user(db).id).id
        samples = streams_contracts.ParsedSamples(offsets_ms=[0, 1000], latitude=[45.0, 45.001], longitude=[7.0, 7.0])
        streams_crud.create_activity_samples(activity_id, samples, db)
        db.commit()
    build = streams_heatmap.build_track
    refused = []

    def delete_meanwhile(latitudes, longitudes):
        with committed_sessions() as other:
            other.execute(sa.text("SET LOCAL lock_timeout = '100ms'"))
            try:
                streams_crud.delete_activity_samples(activity_id, other)
                other.commit()
            except sa.exc.OperationalError as err:
                refused.append(err)
        return build(latitudes, longitudes)

    monkeypatch.setattr(streams_heatmap, "build_track", delete_meanwhile)

    assert streams_migration.store_missing_heatmap_track(activity_id) is True
    assert refused, "the deletion waits until the track is stored"

    with committed_sessions() as db:
        streams_crud.delete_activity_samples(activity_id, db)
        db.commit()
        left = db.scalar(sa.select(sa.func.count()).select_from(streams_models.ActivityHeatmapTrack))
    assert left == 0, "the track goes with its samples"


def _store_samples_without_peaks(committed_sessions, count=1):
    """Commit ``count`` activities with samples and no peaks row, as samples stored before the table are; return ids."""
    ids = []
    with committed_sessions() as db:
        user_id = make_user(db).id
        for _ in range(count):
            activity_id = make_activity(db, user_id).id
            samples = streams_contracts.ParsedSamples(
                offsets_ms=list(range(0, 11000, 1000)), heart_rate=[100.0] * 5 + [160.0] * 6
            )
            streams_crud.create_activity_samples(activity_id, samples, db)
            ids.append(activity_id)
        db.execute(sa.delete(streams_models.ActivityPeaks))
        db.commit()
    return ids


def test_the_samples_missing_peaks_are_counted_and_listed_in_id_order(committed_sessions):
    ids = _store_samples_without_peaks(committed_sessions, 3)

    assert streams_migration.count_samples_missing_peaks() == 3
    assert streams_migration.list_activity_ids_missing_peaks(None, 10) == sorted(ids)
    assert streams_migration.list_activity_ids_missing_peaks(sorted(ids)[0], 10) == sorted(ids)[1:]


def test_missing_peaks_are_stored_once(committed_sessions):
    (activity_id,) = _store_samples_without_peaks(committed_sessions)

    assert streams_migration.store_missing_peaks(activity_id) is True
    assert streams_migration.store_missing_peaks(activity_id) is False

    with committed_sessions() as db:
        stored = streams_crud.get_activities_peaks([activity_id], db)
    assert stored == {activity_id: streams_contracts.ActivityPeaks(160.0, None, None, None, None, None)}
    assert streams_migration.count_samples_missing_peaks() == 0


def test_samples_with_no_peak_still_get_a_row_so_they_are_not_read_again(committed_sessions):
    with committed_sessions() as db:
        activity_id = make_activity(db, make_user(db).id).id
        streams_crud.create_activity_samples(
            activity_id, streams_contracts.ParsedSamples(offsets_ms=[0], elevation=[1.0]), db
        )
        db.execute(sa.delete(streams_models.ActivityPeaks))
        db.commit()

    assert streams_migration.store_missing_peaks(activity_id) is True

    assert streams_migration.count_samples_missing_peaks() == 0


def test_samples_deleted_before_their_peaks_are_stored_store_nothing(committed_sessions):
    (activity_id,) = _store_samples_without_peaks(committed_sessions)
    with committed_sessions() as db:
        streams_crud.delete_activity_samples(activity_id, db)
        db.commit()

    assert streams_migration.store_missing_peaks(activity_id) is False

    with committed_sessions() as db:
        assert db.scalar(sa.select(sa.func.count()).select_from(streams_models.ActivityPeaks)) == 0


def test_samples_cannot_be_deleted_between_reading_them_and_storing_their_peaks(committed_sessions, monkeypatch):
    (activity_id,) = _store_samples_without_peaks(committed_sessions)
    compute = streams_peaks.peaks_of
    refused = []

    def delete_meanwhile(samples):
        with committed_sessions() as other:
            other.execute(sa.text("SET LOCAL lock_timeout = '100ms'"))
            try:
                streams_crud.delete_activity_samples(activity_id, other)
                other.commit()
            except sa.exc.OperationalError as err:
                refused.append(err)
        return compute(samples)

    monkeypatch.setattr(streams_peaks, "peaks_of", delete_meanwhile)

    assert streams_migration.store_missing_peaks(activity_id) is True
    assert refused, "the deletion waits until the peaks are stored"

    with committed_sessions() as db:
        streams_crud.delete_activity_samples(activity_id, db)
        db.commit()
        left = db.scalar(sa.select(sa.func.count()).select_from(streams_models.ActivityPeaks))
    assert left == 0, "the peaks go with their samples"
