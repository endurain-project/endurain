"""CRUD operations for activity stream data."""

import uuid
from dataclasses import asdict

from sqlalchemy import ColumnElement, delete, func, select, update
from sqlalchemy.orm import Session

import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.models as activity_streams_models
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
    """Stage the columnar samples of an activity and their track overview, and flush; the caller commits.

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
        **values,
    )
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


def get_samples_without_overview_after(
    after: uuid.UUID | None, limit: int, db: Session
) -> list[activity_streams_contracts.SamplesPositions]:
    """Return a bounded batch of the samples without a track overview yet, in activity order after a position.

    Args:
        after: Return the samples of the activities after this id; ``None`` from the first.
        limit: Maximum number of samples rows to return.
        db: Database session.

    Returns:
        The positions of each samples row.
    """
    model = activity_streams_models.ActivitySamples
    stmt = (
        select(model.activity_id, model.latitude, model.longitude)
        .where(*_without_overview_after(after))
        .order_by(model.activity_id)
        .limit(limit)
    )
    return [
        activity_streams_contracts.SamplesPositions(
            activity_id=row.activity_id, latitude=row.latitude, longitude=row.longitude
        )
        for row in db.execute(stmt)
    ]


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


def set_track_overviews(samples: list[activity_streams_contracts.SamplesPositions], db: Session) -> None:
    """Compute and stage the track overview of each samples row (flushed, not committed).

    The overview is computed as :func:`create_activity_samples` computes it for new samples, so a row it finds no line
    in gets the empty overview and is not read again. A row stored again since its positions were read already has the
    overview of its new positions and is left alone.

    Args:
        samples: The positions of the samples rows.
        db: Database session.
    """
    model = activity_streams_models.ActivitySamples
    for positions in samples:
        db.execute(
            update(model)
            .where(model.activity_id == positions.activity_id, model.track_overview.is_(None))
            .values(track_overview=activity_streams_track_overview.overview_of(positions.latitude, positions.longitude))
        )
    db.flush()
