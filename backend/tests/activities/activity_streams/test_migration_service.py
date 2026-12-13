"""The heatmap track backfill's write, against what another session does to the same samples meanwhile."""

import sqlalchemy as sa

import modules.activities.activity_streams.contracts as streams_contracts
import modules.activities.activity_streams.crud as streams_crud
import modules.activities.activity_streams.heatmap as streams_heatmap
import modules.activities.activity_streams.migration_service as streams_migration
import modules.activities.activity_streams.models as streams_models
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
