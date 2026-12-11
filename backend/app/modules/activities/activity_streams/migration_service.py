"""The activity-streams operations the heatmap track and track overview backfill data migrations need, and nothing else.

Imported only by ``app/migrations``. Each operation opens its own session, and each write owns its commit, which CRUD
never performs.
"""

import uuid

import core.database as core_database
import modules.activities.activity_streams.crud as activity_streams_crud
import modules.activities.activity_streams.heatmap as activity_streams_heatmap


def count_samples_missing_heatmap_track() -> int:
    """Count the samples rows with positions that have no heatmap track.

    Returns:
        The number of such rows.
    """
    with core_database.SessionLocal() as db:
        return activity_streams_crud.count_samples_missing_heatmap_track(db)


def list_activity_ids_missing_heatmap_track(after: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    """List the activities whose samples have positions and no heatmap track, in id order.

    Args:
        after: The last id of the previous page, or ``None`` for the first page.
        limit: The most ids to return.

    Returns:
        The activity ids.
    """
    with core_database.SessionLocal() as db:
        return activity_streams_crud.list_activity_ids_missing_heatmap_track(after, limit, db)


def store_missing_heatmap_track(activity_id: uuid.UUID) -> bool:
    """Build the heatmap track of an activity's samples and store it unless it has one, in one transaction.

    The samples row is locked first, so samples deleted or stored again meanwhile wait for the track and delete it with
    the old samples; samples deleted before that leave nothing to build.

    Args:
        activity_id: The activity whose samples have no track.

    Returns:
        Whether a track was stored.
    """
    with core_database.SessionLocal() as db:
        if not activity_streams_crud.lock_samples_missing_heatmap_track(activity_id, db):
            return False
        latitudes, longitudes = activity_streams_crud.get_activities_positions([activity_id], db)[activity_id]
        track = activity_streams_heatmap.build_track(latitudes, longitudes)
        if track is None:
            return False
        activity_streams_crud.create_heatmap_track(activity_id, track, db)
        db.commit()
        return True


def fill_track_overviews_after(after: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    """Compute the track overview of a batch of the samples that have none, in activity order, and commit it.

    Args:
        after: Fill the samples of the activities after this id; ``None`` from the first.
        limit: The most samples rows to fill.

    Returns:
        The activities whose samples were filled, in id order; empty when none is left after the position.
    """
    with core_database.SessionLocal() as db:
        batch = activity_streams_crud.get_samples_without_overview_after(after, limit, db)
        activity_streams_crud.set_track_overviews(batch, db)
        db.commit()
    return [positions.activity_id for positions in batch]


def count_samples_without_overview_after(after: uuid.UUID | None) -> int:
    """Count the samples without a track overview yet, after a position in activity order.

    Args:
        after: Count the samples of the activities after this id; ``None`` counts them all.

    Returns:
        How many there are.
    """
    with core_database.SessionLocal() as db:
        return activity_streams_crud.count_samples_without_overview_after(after, db)
