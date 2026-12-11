"""CRUD operations for activity stream data."""

import uuid
from dataclasses import asdict

from sqlalchemy import ColumnElement, Integer, column, delete, distinct, exists, func, select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.models as activity_streams_models
import modules.activities.activity_streams.schema as activity_streams_schema
import modules.activities.activity_streams.serializers as activity_streams_serializers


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
    """Stage the columnar samples of an activity and flush; the caller commits.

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
    row = activity_streams_models.ActivitySamples(activity_id=activity_id, **values)
    db.add(row)
    db.flush()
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
    """Delete the columnar samples of an activity; the caller commits.

    Args:
        activity_id: The activity identifier.
        db: Database session.
    """
    db.execute(
        delete(activity_streams_models.ActivitySamples).where(
            activity_streams_models.ActivitySamples.activity_id == activity_id
        )
    )
    db.flush()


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
    track: activity_streams_contracts.HeatmapTrack,
    db: Session,
) -> None:
    """Stage the heatmap track derived from an activity's samples and flush; the caller commits.

    Args:
        activity_id: The activity whose samples were just stored.
        track: The track built from the samples.
        db: Database session.
    """
    db.add(activity_streams_models.ActivityHeatmapTrack(activity_id=activity_id, **asdict(track)))
    db.flush()


def create_missing_heatmap_track(
    activity_id: uuid.UUID,
    track: activity_streams_contracts.HeatmapTrack,
    db: Session,
) -> bool:
    """Stage an activity's heatmap track unless it already has one, and flush; the caller commits.

    A writer that stores the samples again at the same time stores its own track, which this leaves alone.

    Args:
        activity_id: The activity whose samples the track was built from.
        track: The track.
        db: Database session.

    Returns:
        Whether the track was inserted.
    """
    stmt = (
        insert(activity_streams_models.ActivityHeatmapTrack)
        .values(activity_id=activity_id, **asdict(track))
        .on_conflict_do_nothing(index_elements=["activity_id"])
        .returning(activity_streams_models.ActivityHeatmapTrack.activity_id)
    )
    inserted = db.execute(stmt).scalar_one_or_none() is not None
    db.flush()
    return inserted


def _missing_heatmap_track_condition() -> ColumnElement[bool]:
    """Return the condition of a samples row with positions and no heatmap track.

    Returns:
        The SQL condition on ``activity_samples``.
    """
    samples = activity_streams_models.ActivitySamples
    track = activity_streams_models.ActivityHeatmapTrack
    return samples.latitude.is_not(None) & ~exists().where(track.activity_id == samples.activity_id)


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


def aggregate_heatmap_cells(
    activity_ids: list[uuid.UUID],
    *,
    min_x: int,
    max_x: int,
    min_y: int,
    max_y: int,
    divisor: int,
    coarse: bool,
    db: Session,
) -> list[activity_streams_contracts.HeatmapCellCount]:
    """Count, for each cell of a grid, the activities whose heatmap track has a point in it.

    Only the points inside the box are read, and a track whose bounding box misses it is skipped without reading its
    points. Performs no access check: which activities count is decided before this is reached.

    Args:
        activity_ids: The activities to aggregate, already scoped to the caller.
        min_x: Left edge of the box, in base-zoom pixels.
        max_x: Right edge of the box, in base-zoom pixels.
        min_y: Top edge of the box, in base-zoom pixels.
        max_y: Bottom edge of the box, in base-zoom pixels.
        divisor: Side of a cell, in base-zoom pixels.
        coarse: Whether to read the coarse tracks instead of the fine ones.
        db: Database session.

    Returns:
        The cells with at least one point, in no particular order.
    """
    if not activity_ids:
        return []
    track = activity_streams_models.ActivityHeatmapTrack
    xs, ys = (track.coarse_x, track.coarse_y) if coarse else (track.fine_x, track.fine_y)
    points = func.unnest(xs, ys).table_valued(column("x", Integer), column("y", Integer)).render_derived("points")
    cell_x = (points.c.x // divisor).label("cell_x")
    cell_y = (points.c.y // divisor).label("cell_y")
    stmt = (
        select(cell_x, cell_y, func.count(distinct(track.activity_id)).label("activities"))
        .select_from(track)
        .join(points, true())
        .where(
            track.activity_id.in_(activity_ids),
            track.max_x >= min_x,
            track.min_x <= max_x,
            track.max_y >= min_y,
            track.min_y <= max_y,
            points.c.x.between(min_x, max_x),
            points.c.y.between(min_y, max_y),
        )
        .group_by(cell_x, cell_y)
    )
    return [
        activity_streams_contracts.HeatmapCellCount(cell_x=row.cell_x, cell_y=row.cell_y, count=row.activities)
        for row in db.execute(stmt)
    ]


def get_heatmap_extent(activity_ids: list[uuid.UUID], db: Session) -> tuple[int, int, int, int] | None:
    """Return the box holding every point of several activities' heatmap tracks.

    Performs no access check: which activities count is decided before this is reached.

    Args:
        activity_ids: The activities, already scoped to the caller.
        db: Database session.

    Returns:
        ``(min_x, max_x, min_y, max_y)`` in base-zoom pixels, or ``None`` when no track has a point.
    """
    if not activity_ids:
        return None
    track = activity_streams_models.ActivityHeatmapTrack
    row = db.execute(
        select(func.min(track.min_x), func.max(track.max_x), func.min(track.min_y), func.max(track.max_y)).where(
            track.activity_id.in_(activity_ids)
        )
    ).one()
    min_x, max_x, min_y, max_y = row
    # The aggregates are NULL together, when no track has a point.
    if min_x is None or max_x is None or min_y is None or max_y is None:
        return None
    return min_x, max_x, min_y, max_y
