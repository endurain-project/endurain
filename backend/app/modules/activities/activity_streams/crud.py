"""CRUD operations for activity stream data."""

import uuid
from dataclasses import asdict
from datetime import datetime

from sqlalchemy import ColumnElement, Integer, column, delete, exists, func, select, text, true, update
from sqlalchemy.orm import Session

import core.database as core_database
import core.pagination as core_pagination
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.models as activity_streams_models
import modules.activities.activity_streams.peaks as activity_streams_peaks
import modules.activities.activity_streams.schema as activity_streams_schema
import modules.activities.activity_streams.serializers as activity_streams_serializers
import modules.activities.activity_streams.track_overview as activity_streams_track_overview


def get_activity_streams(
    activity_id: uuid.UUID,
    db: Session,
) -> list[activity_streams_schema.ActivityStreamsRead]:
    """Get every stream belonging to an activity.

    Performs no access check and no per-type masking: both are decided by
    :mod:`modules.activities.activity_streams.service`.

    Args:
        activity_id: The activity identifier.
        db: Database session.

    Returns:
        The activity's streams, empty when it has none.
    """
    stmt = select(activity_streams_models.ActivityStreams).where(
        activity_streams_models.ActivityStreams.activity_id == activity_id,
    )
    activity_streams: list[activity_streams_models.ActivityStreams] = list(db.scalars(stmt).all())

    return activity_streams_serializers.to_read_schemas(activity_streams)


def delete_activity_streams(activity_id: uuid.UUID, db: Session) -> None:
    """Stage the removal of every stream an activity stored before the columnar samples (flushed, not committed).

    Args:
        activity_id: The parent activity ID.
        db: Database session.
    """
    db.execute(
        delete(activity_streams_models.ActivityStreams).where(
            activity_streams_models.ActivityStreams.activity_id == activity_id
        )
    )
    db.flush()


def create_activity_samples(
    activity_id: uuid.UUID,
    samples: activity_streams_contracts.ParsedSamples,
    db: Session,
) -> activity_streams_models.ActivitySamples:
    """Stage the columnar samples of an activity with their track overview and peaks, and flush; the caller commits.

    The peaks are derived from the samples here, so every writer of samples stores them with the samples.

    Args:
        activity_id: The activity the samples belong to.
        samples: The validated samples.
        db: Database session.

    Returns:
        The staged row.
    """
    values = asdict(samples)
    # The driver refuses an array that mixes ints and floats, and a whole-number sample is an int.
    for name in activity_streams_constants.SAMPLE_CHANNELS:
        if values[name] is not None:
            values[name] = [None if value is None else float(value) for value in values[name]]
    row = activity_streams_models.ActivitySamples(
        activity_id=activity_id,
        track_overview=activity_streams_track_overview.overview_of(samples.latitude, samples.longitude),
        # The statement's own time, not the transaction's: samples replaced within one transaction get a later stamp.
        stored_at=func.clock_timestamp(),
        **values,
    )
    db.add(row)
    # The peaks reference the samples row, which the unit of work does not know to insert first.
    db.flush()
    create_peaks(activity_id, activity_streams_peaks.peaks_of(samples), db)
    return row


def get_activity_samples(
    activity_id: uuid.UUID,
    db: Session,
) -> activity_streams_contracts.ParsedSamples | None:
    """Get the columnar samples of an activity.

    Performs no access check and no masking: both are decided by the service that reads them.

    Args:
        activity_id: The activity identifier.
        db: Database session.

    Returns:
        The samples, or ``None`` when the activity has none.
    """
    row = db.get(activity_streams_models.ActivitySamples, activity_id)
    return None if row is None else activity_streams_serializers.to_parsed_samples(row)


def get_activities_samples(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> dict[uuid.UUID, activity_streams_contracts.ParsedSamples]:
    """Get the columnar samples of several activities in one query.

    Performs no access check: which activities the caller may read is decided before this is reached.

    Args:
        activity_ids: The activities to read, already scoped to the caller.
        db: Database session.

    Returns:
        The samples keyed by activity identifier; an activity without samples is absent.
    """
    if not activity_ids:
        return {}
    stmt = select(activity_streams_models.ActivitySamples).where(
        activity_streams_models.ActivitySamples.activity_id.in_(activity_ids)
    )
    return {row.activity_id: activity_streams_serializers.to_parsed_samples(row) for row in db.scalars(stmt).all()}


def delete_activity_samples(activity_id: uuid.UUID, db: Session) -> None:
    """Delete the columnar samples of an activity and their peaks; the caller commits.

    The peaks are deleted first through the session, so a peaks row the session holds is dropped with them and the
    samples can be stored again in the same session; the foreign key alone would delete the row behind the session's
    back.

    Args:
        activity_id: The activity identifier.
        db: Database session.
    """
    db.execute(
        delete(activity_streams_models.ActivityPeaks).where(
            activity_streams_models.ActivityPeaks.activity_id == activity_id
        )
    )
    db.execute(
        delete(activity_streams_models.ActivitySamples).where(
            activity_streams_models.ActivitySamples.activity_id == activity_id
        )
    )
    db.flush()


def get_activities_peaks(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> dict[uuid.UUID, activity_streams_contracts.ActivityPeaks]:
    """Get the peaks of several activities' samples in one query.

    Performs no access check: which activities the caller may read is decided before this is reached.

    Args:
        activity_ids: The activities to read, already scoped to the caller.
        db: Database session.

    Returns:
        The peaks keyed by activity identifier; an activity without samples is absent.
    """
    if not activity_ids:
        return {}
    stmt = select(activity_streams_models.ActivityPeaks).where(
        activity_streams_models.ActivityPeaks.activity_id.in_(activity_ids)
    )
    return {row.activity_id: activity_streams_serializers.to_activity_peaks(row) for row in db.scalars(stmt).all()}


def create_peaks(
    activity_id: uuid.UUID,
    peaks: activity_streams_contracts.ActivityPeaks,
    db: Session,
) -> None:
    """Stage the peaks derived from an activity's samples and flush; the caller commits.

    Args:
        activity_id: The activity whose samples the peaks are derived from.
        peaks: The peaks computed from the samples.
        db: Database session.
    """
    db.add(activity_streams_models.ActivityPeaks(activity_id=activity_id, **asdict(peaks)))
    db.flush()


def lock_samples_missing_peaks(activity_id: uuid.UUID, db: Session) -> bool:
    """Lock an activity's samples row against deletion while its peaks are computed, if it needs them.

    The lock is the one a foreign key takes, so readers and writers of other columns go on; a deletion waits for the
    caller's transaction and then deletes the peaks with the samples.

    Args:
        activity_id: The activity.
        db: Database session; the lock is held until its transaction ends.

    Returns:
        Whether the samples are stored and have no peaks.
    """
    samples = activity_streams_models.ActivitySamples
    stmt = (
        select(samples.activity_id)
        .where(samples.activity_id == activity_id, _missing_peaks_condition())
        .with_for_update(read=True, key_share=True)
    )
    return db.scalar(stmt) is not None


def _missing_peaks_condition() -> ColumnElement[bool]:
    """Return the condition of a samples row with no peaks row.

    Returns:
        The SQL condition on ``activity_samples``.
    """
    samples = activity_streams_models.ActivitySamples
    peaks = activity_streams_models.ActivityPeaks
    # Every samples row has a peaks row, one whose columns are all NULL included.
    return ~exists().where(peaks.activity_id == samples.activity_id)


def count_samples_missing_peaks(db: Session) -> int:
    """Count the samples rows that have no peaks.

    Args:
        db: Database session.

    Returns:
        The number of such rows.
    """
    stmt = select(func.count()).select_from(activity_streams_models.ActivitySamples).where(_missing_peaks_condition())
    return db.scalar(stmt) or 0


def list_activity_ids_missing_peaks(after: uuid.UUID | None, limit: int, db: Session) -> list[uuid.UUID]:
    """List the activities whose samples have no peaks, in id order.

    Args:
        after: The last id of the previous page, or ``None`` for the first page.
        limit: The most ids to return.
        db: Database session.

    Returns:
        The activity ids.
    """
    samples = activity_streams_models.ActivitySamples
    stmt = select(samples.activity_id).where(_missing_peaks_condition())
    if after is not None:
        stmt = stmt.where(samples.activity_id > after)
    return list(db.scalars(stmt.order_by(samples.activity_id).limit(limit)))


def get_activities_positions(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> dict[uuid.UUID, tuple[list[float | None], list[float | None]]]:
    """Get the latitude and longitude columns of several activities' samples in one query, and nothing else.

    Performs no access check: which activities the caller may read is decided before this is reached.

    Args:
        activity_ids: The activities to read, already scoped to the caller.
        db: Database session.

    Returns:
        ``(latitudes, longitudes)`` by activity identifier; an activity without positioned samples is absent.
    """
    if not activity_ids:
        return {}
    model = activity_streams_models.ActivitySamples
    stmt = select(model.activity_id, model.latitude, model.longitude).where(
        model.activity_id.in_(activity_ids), model.latitude.is_not(None)
    )
    return {row.activity_id: (row.latitude, row.longitude) for row in db.execute(stmt)}


def create_heatmap_track(
    activity_id: uuid.UUID,
    track: list[activity_streams_contracts.HeatmapTrackGrid],
    db: Session,
) -> None:
    """Stage the heatmap track derived from an activity's samples and flush; the caller commits.

    Args:
        activity_id: The activity whose samples were just stored.
        track: The track built from the samples.
        db: Database session.
    """
    db.add_all(activity_streams_models.ActivityHeatmapTrack(activity_id=activity_id, **asdict(grid)) for grid in track)
    db.flush()


def lock_samples_missing_heatmap_track(activity_id: uuid.UUID, db: Session) -> bool:
    """Lock an activity's samples row against deletion while its heatmap track is built, if it needs one.

    The lock is the one a foreign key takes, so readers and writers of other columns go on; a deletion waits for the
    caller's transaction and then deletes the track with the samples.

    Args:
        activity_id: The activity.
        db: Database session; the lock is held until its transaction ends.

    Returns:
        Whether the samples are stored, have positions and have no track.
    """
    samples = activity_streams_models.ActivitySamples
    stmt = (
        select(samples.activity_id)
        .where(samples.activity_id == activity_id, _missing_heatmap_track_condition())
        .with_for_update(read=True, key_share=True)
    )
    return db.scalar(stmt) is not None


def _missing_heatmap_track_condition() -> ColumnElement[bool]:
    """Return the condition of a samples row with positions and no heatmap track.

    Returns:
        The SQL condition on ``activity_samples``.
    """
    samples = activity_streams_models.ActivitySamples
    track = activity_streams_models.ActivityHeatmapTrack
    # Every track has a row at the highest grid zoom, an empty one included.
    return samples.latitude.is_not(None) & ~exists().where(
        track.activity_id == samples.activity_id,
        track.zoom == activity_streams_constants.HEATMAP_MAX_GRID_ZOOM,
    )


def count_samples_missing_heatmap_track(db: Session) -> int:
    """Count the samples rows with positions that have no heatmap track.

    Args:
        db: Database session.

    Returns:
        The number of such rows.
    """
    stmt = (
        select(func.count())
        .select_from(activity_streams_models.ActivitySamples)
        .where(_missing_heatmap_track_condition())
    )
    return db.scalar(stmt) or 0


def list_activity_ids_missing_heatmap_track(after: uuid.UUID | None, limit: int, db: Session) -> list[uuid.UUID]:
    """List the activities whose samples have positions and no heatmap track, in id order.

    Args:
        after: The last id of the previous page, or ``None`` for the first page.
        limit: The most ids to return.
        db: Database session.

    Returns:
        The activity ids.
    """
    samples = activity_streams_models.ActivitySamples
    stmt = select(samples.activity_id).where(_missing_heatmap_track_condition())
    if after is not None:
        stmt = stmt.where(samples.activity_id > after)
    return list(db.scalars(stmt.order_by(samples.activity_id).limit(limit)))


def list_samples_stamps(
    db: Session, *, after_id: uuid.UUID | None = None, limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE
) -> list[tuple[uuid.UUID, datetime]]:
    """Return one id-ordered page of the activities that have a samples row, with when each was stored.

    Args:
        db: Database session.
        after_id: Return only activities with an id greater than this.
        limit: Maximum number of pairs to return.

    Returns:
        ``(activity_id, stored_at)`` pairs.
    """
    samples = activity_streams_models.ActivitySamples
    stmt = select(samples.activity_id, samples.stored_at)
    if after_id is not None:
        stmt = stmt.where(samples.activity_id > after_id)
    return [(row.activity_id, row.stored_at) for row in db.execute(stmt.order_by(samples.activity_id).limit(limit))]


def get_samples_stored_at(activity_id: uuid.UUID, db: Session) -> datetime | None:
    """Return when an activity's samples were stored.

    Args:
        activity_id: The activity identifier.
        db: Database session.

    Returns:
        The stamp, or ``None`` when the activity has no samples row.
    """
    samples = activity_streams_models.ActivitySamples
    return db.scalar(select(samples.stored_at).where(samples.activity_id == activity_id))


def count_activities_with_samples(db: Session, *, after_id: uuid.UUID | None = None) -> int:
    """Count the activities that have a samples row.

    Args:
        db: Database session.
        after_id: Count only activities with an id greater than this.

    Returns:
        How many there are.
    """
    samples = activity_streams_models.ActivitySamples
    stmt = select(func.count()).select_from(samples)
    if after_id is not None:
        stmt = stmt.where(samples.activity_id > after_id)
    return db.scalar(stmt) or 0


def aggregate_heatmap_cells(
    activity_ids: list[uuid.UUID],
    *,
    zoom: int,
    min_x: int,
    max_x: int,
    min_y: int,
    max_y: int,
    db: Session,
) -> list[activity_streams_contracts.HeatmapCellCount]:
    """Count, for each cell of a box of a grid, the activities whose route passes through it.

    A track lists each of its cells once, so the activities through a cell are the rows that list it. A track whose
    bounding box misses the box is skipped without reading its cells. Performs no access check: which activities count
    is decided before this is reached.

    Args:
        activity_ids: The activities to aggregate, already scoped to the caller.
        zoom: The zoom of the grid.
        min_x: First column of the box.
        max_x: Last column of the box.
        min_y: First row of the box.
        max_y: Last row of the box.
        db: Database session.

    Returns:
        The cells of the box with at least one activity through them, in no particular order.
    """
    if not activity_ids:
        return []
    track = activity_streams_models.ActivityHeatmapTrack
    cells = (
        func.unnest(track.cell_x, track.cell_y)
        .table_valued(column("x", Integer), column("y", Integer))
        .render_derived("cells")
    )
    stmt = (
        select(cells.c.x, cells.c.y, func.count().label("activities"))
        .select_from(track)
        .join(cells, true())
        .where(
            track.activity_id.in_(activity_ids),
            track.zoom == zoom,
            track.max_x >= min_x,
            track.min_x <= max_x,
            track.max_y >= min_y,
            track.min_y <= max_y,
            cells.c.x.between(min_x, max_x),
            cells.c.y.between(min_y, max_y),
        )
        .group_by(cells.c.x, cells.c.y)
    )
    # The planner does not know how many cells the arrays hold and expects a handful, for which it sorts; the millions a
    # large account has are then sorted on disk, twice as slow as hashing them. Holds until the transaction ends.
    db.execute(text("SET LOCAL enable_sort = off"))
    return [
        activity_streams_contracts.HeatmapCellCount(cell_x=row.x, cell_y=row.y, count=row.activities)
        for row in db.execute(stmt)
    ]


def get_heatmap_extent(activity_ids: list[uuid.UUID], db: Session) -> tuple[int, int, int, int] | None:
    """Return the box holding every cell of several activities' heatmap tracks.

    Performs no access check: which activities count is decided before this is reached.

    Args:
        activity_ids: The activities, already scoped to the caller.
        db: Database session.

    Returns:
        ``(min_x, max_x, min_y, max_y)`` in cells of the ``HEATMAP_MAX_GRID_ZOOM`` grid, or ``None`` when no track has
        a cell.
    """
    if not activity_ids:
        return None
    track = activity_streams_models.ActivityHeatmapTrack
    row = db.execute(
        select(func.min(track.min_x), func.max(track.max_x), func.min(track.min_y), func.max(track.max_y)).where(
            track.activity_id.in_(activity_ids), track.zoom == activity_streams_constants.HEATMAP_MAX_GRID_ZOOM
        )
    ).one()
    min_x, max_x, min_y, max_y = row
    # The aggregates are NULL together, when no track has a cell.
    if min_x is None or max_x is None or min_y is None or max_y is None:
        return None
    return min_x, max_x, min_y, max_y


def get_track_overviews(activity_ids: list[uuid.UUID], db: Session) -> list[activity_streams_contracts.TrackOverview]:
    """Return the drawable track overviews of the given activities.

    Performs no access check: which activities the caller may read is decided before this is reached. An activity
    without samples, or whose overview is not computed yet or has no line to draw, is left out.

    Args:
        activity_ids: The activities to read, one slice already scoped to the caller.
        db: Database session.

    Returns:
        One overview per activity that has one, in no particular order.
    """
    if not activity_ids:
        return []
    model = activity_streams_models.ActivitySamples
    stmt = select(model.activity_id, model.track_overview).where(
        model.activity_id.in_(activity_ids),
        model.track_overview.is_not(None),
        model.track_overview != "",
    )
    return [
        activity_streams_contracts.TrackOverview(activity_id=activity_id, track=track)
        for activity_id, track in db.execute(stmt).all()
        if track
    ]


def list_activity_ids_without_overview_after(after: uuid.UUID | None, limit: int, db: Session) -> list[uuid.UUID]:
    """List the activities whose samples have no track overview yet, in id order after a position.

    Args:
        after: List the activities after this id; ``None`` from the first.
        limit: The most ids to return.
        db: Database session.

    Returns:
        The activity ids.
    """
    model = activity_streams_models.ActivitySamples
    stmt = select(model.activity_id).where(*_without_overview_after(after)).order_by(model.activity_id).limit(limit)
    return list(db.scalars(stmt))


def count_samples_without_overview_after(after: uuid.UUID | None, db: Session) -> int:
    """Count the samples without a track overview yet, after a position in activity order.

    Args:
        after: Count the samples of the activities after this id; ``None`` counts them all.
        db: Database session.

    Returns:
        How many there are.
    """
    stmt = (
        select(func.count()).select_from(activity_streams_models.ActivitySamples).where(*_without_overview_after(after))
    )
    return db.scalar(stmt) or 0


def _without_overview_after(after: uuid.UUID | None) -> list[ColumnElement[bool]]:
    """Return the conditions of the samples without a track overview yet, after a position in activity order.

    Args:
        after: Keep the samples of the activities after this id; ``None`` keeps them all.

    Returns:
        The conditions, to combine with ``AND``.
    """
    model = activity_streams_models.ActivitySamples
    conditions: list[ColumnElement[bool]] = [model.track_overview.is_(None)]
    if after is not None:
        conditions.append(model.activity_id > after)
    return conditions


def set_missing_track_overview(activity_id: uuid.UUID, db: Session) -> bool:
    """Compute and stage the track overview of an activity's samples if they have none yet (flushed, not committed).

    The overview is computed as :func:`create_activity_samples` computes it for new samples, so samples it finds no line
    in get the empty overview and are not read again. Samples stored again since their positions were read already have
    the overview of their new positions and are left alone.

    Args:
        activity_id: The activity whose samples to fill.
        db: Database session.

    Returns:
        Whether the samples got an overview; False when they have one or are gone.
    """
    model = activity_streams_models.ActivitySamples
    positions = db.execute(
        select(model.latitude, model.longitude).where(model.activity_id == activity_id, model.track_overview.is_(None))
    ).one_or_none()
    if positions is None:
        return False
    filled = core_database.rowcount(
        db,
        update(model)
        .where(model.activity_id == activity_id, model.track_overview.is_(None))
        .values(track_overview=activity_streams_track_overview.overview_of(positions.latitude, positions.longitude)),
    )
    db.flush()
    return filled == 1
