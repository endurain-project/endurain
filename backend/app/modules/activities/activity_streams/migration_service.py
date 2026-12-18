"""The activity-streams operations the heatmap track, track overview and peaks backfill data migrations need.

Imported only by ``app/migrations``. Each operation opens its own session, and each write owns its commit, which CRUD
never performs.
"""

import uuid

import core.database as core_database
import modules.activities.activity_streams.crud as activity_streams_crud
import modules.activities.activity_streams.heatmap as activity_streams_heatmap
import modules.activities.activity_streams.peaks as activity_streams_peaks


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


def count_samples_missing_peaks() -> int:
    """Count the samples rows that have no peaks.

    Returns:
        The number of such rows.
    """
    with core_database.SessionLocal() as db:
        return activity_streams_crud.count_samples_missing_peaks(db)


def list_activity_ids_missing_peaks(after: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    """List the activities whose samples have no peaks, in id order.

    Args:
        after: The last id of the previous page, or ``None`` for the first page.
        limit: The most ids to return.

    Returns:
        The activity ids.
    """
    with core_database.SessionLocal() as db:
        return activity_streams_crud.list_activity_ids_missing_peaks(after, limit, db)


def store_missing_peaks(activity_id: uuid.UUID) -> bool:
    """Compute the peaks of an activity's samples and store them unless they are stored, in one transaction.

    The samples row is locked first, so samples deleted or stored again meanwhile wait for the peaks and delete them
    with the old samples; samples deleted before that leave nothing to compute.

    Args:
        activity_id: The activity whose samples have no peaks.

    Returns:
        Whether peaks were stored.
    """
    with core_database.SessionLocal() as db:
        if not activity_streams_crud.lock_samples_missing_peaks(activity_id, db):
            return False
        samples = activity_streams_crud.get_activities_samples([activity_id], db)[activity_id]
        activity_streams_crud.create_peaks(activity_id, activity_streams_peaks.peaks_of(samples), db)
        db.commit()
        return True


def list_activity_ids_without_overview_after(after: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    """List the activities whose samples have no track overview yet, in id order after a position.

    Args:
        after: List the activities after this id; ``None`` from the first.
        limit: The most ids to return.

    Returns:
        The activity ids.
    """
    with core_database.SessionLocal() as db:
        return activity_streams_crud.list_activity_ids_without_overview_after(after, limit, db)


def fill_track_overview(activity_id: uuid.UUID) -> bool:
    """Compute the track overview of an activity's samples unless they have one, in one transaction.

    Args:
        activity_id: The activity whose samples have no overview.

    Returns:
        Whether the samples got an overview; False when they have one or are gone.
    """
    with core_database.SessionLocal() as db:
        filled = activity_streams_crud.set_missing_track_overview(activity_id, db)
        db.commit()
        return filled


def count_samples_without_overview_after(after: uuid.UUID | None) -> int:
    """Count the samples without a track overview yet, after a position in activity order.

    Args:
        after: Count the samples of the activities after this id; ``None`` counts them all.

    Returns:
        How many there are.
    """
    with core_database.SessionLocal() as db:
        return activity_streams_crud.count_samples_without_overview_after(after, db)
