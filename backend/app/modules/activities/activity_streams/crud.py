"""CRUD operations for activity stream data."""

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Any

from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Float,
    Integer,
    Row,
    Select,
    Subquery,
    Uuid,
    and_,
    case,
    column,
    delete,
    exists,
    func,
    insert,
    literal,
    or_,
    select,
    text,
    true,
    tuple_,
    union_all,
    update,
)
from sqlalchemy.orm import Session

import core.database as core_database
import core.pagination as core_pagination
import modules.activities.activity_streams.best_efforts as activity_streams_best_efforts
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.models as activity_streams_models
import modules.activities.activity_streams.peaks as activity_streams_peaks
import modules.activities.activity_streams.serializers as activity_streams_serializers
import modules.activities.activity_streams.track_overview as activity_streams_track_overview


def create_activity_samples(
    activity_id: uuid.UUID,
    samples: activity_streams_contracts.ParsedSamples,
    db: Session,
) -> activity_streams_models.ActivitySamples:
    """Stage an activity's samples with their track overview, peaks and best efforts, and flush; the caller commits.

    The peaks and best efforts are derived from the samples here, so every writer of samples stores them with the
    samples.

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
    # The peaks and best efforts reference the samples row, which the unit of work does not know to insert first.
    db.flush()
    create_peaks(activity_id, activity_streams_peaks.peaks_of(samples), db)
    create_best_efforts(activity_id, activity_streams_best_efforts.best_efforts_of(samples), db)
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


def get_retained_start_offsets(windows: dict[uuid.UUID, tuple[int, int]], db: Session) -> dict[uuid.UUID, int]:
    """Return the first sample offset inside each trim window, without reading the sample channels.

    Args:
        windows: Inclusive recording-relative trim bounds by activity.
        db: Database session.

    Returns:
        The first retained offset by activity; a window with no sample is absent.
    """
    if not windows:
        return {}
    samples = activity_streams_models.ActivitySamples
    offsets = func.unnest(samples.offsets_ms).table_valued(column("offset_ms", Integer)).render_derived("offsets")
    lower = case({activity_id: keep_from for activity_id, (keep_from, _) in windows.items()}, value=samples.activity_id)
    upper = case({activity_id: keep_to for activity_id, (_, keep_to) in windows.items()}, value=samples.activity_id)
    stmt = (
        select(samples.activity_id, func.min(offsets.c.offset_ms).label("first_retained_offset_ms"))
        .select_from(samples)
        .join(offsets, true())
        .where(samples.activity_id.in_(windows), offsets.c.offset_ms >= lower, offsets.c.offset_ms <= upper)
        .group_by(samples.activity_id)
    )
    return {activity_id: offset for activity_id, offset in db.execute(stmt)}


def delete_activity_samples(activity_id: uuid.UUID, db: Session) -> None:
    """Delete the columnar samples of an activity with their peaks and best efforts; the caller commits.

    The peaks are deleted first through the session, so a peaks row the session holds is dropped with them and the
    samples can be stored again in the same session; the foreign key alone would delete the row behind the session's
    back. The best efforts are inserted without entering the session, so the foreign key deletes them.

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


def delete_peaks(activity_id: uuid.UUID, db: Session) -> None:
    """Stage removal of an activity's stored peaks; the caller commits.

    Args:
        activity_id: The activity whose peaks are replaced.
        db: Database session.
    """
    db.execute(
        delete(activity_streams_models.ActivityPeaks).where(
            activity_streams_models.ActivityPeaks.activity_id == activity_id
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

    Args:
        activity_id: The activity.
        db: Database session; the lock is held until its transaction ends.

    Returns:
        Whether the samples are stored and have no peaks.
    """
    return _lock_samples(activity_id, _missing_peaks_condition(), db)


def _lock_samples(activity_id: uuid.UUID, condition: ColumnElement[bool], db: Session) -> bool:
    """Lock an activity's samples row against deletion, if it meets a condition.

    The lock is the one a foreign key takes, so readers and writers of other columns go on; a deletion waits for the
    caller's transaction and then deletes with the samples what that transaction stored from them.

    Args:
        activity_id: The activity.
        condition: The SQL condition on ``activity_samples`` the row has to meet.
        db: Database session; the lock is held until its transaction ends.

    Returns:
        Whether the samples are stored and meet the condition.
    """
    samples = activity_streams_models.ActivitySamples
    stmt = (
        select(samples.activity_id)
        .where(samples.activity_id == activity_id, condition)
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


def create_best_efforts(
    activity_id: uuid.UUID,
    efforts: list[activity_streams_contracts.BestEffort],
    db: Session,
) -> None:
    """Insert the best efforts derived from an activity's samples in one statement; the caller commits.

    Args:
        activity_id: The activity whose samples the efforts are derived from.
        efforts: The efforts computed from the samples; none inserts nothing.
        db: Database session.
    """
    if not efforts:
        return
    db.execute(
        insert(activity_streams_models.ActivityBestEffort),
        [{**asdict(effort), "activity_id": activity_id, "kind": effort.kind.stored} for effort in efforts],
    )


def _is_fastest_distance(kind: activity_streams_constants.EffortKind) -> bool:
    """Return whether a kind's value is a time, so that less of it is better.

    Args:
        kind: What is measured.

    Returns:
        True for a distance and False for a power window.
    """
    return kind in activity_streams_constants.EFFORT_DISTANCE_METERS


def _reaches(
    value: ColumnElement[float], kind: activity_streams_constants.EffortKind, bound: float
) -> ColumnElement[bool]:
    """Match the values of a kind that are at least as good as a bound.

    Args:
        value: The column that holds the values.
        kind: What is measured.
        bound: Seconds of a distance, or watts of a power window.

    Returns:
        The condition.
    """
    return value <= bound if _is_fastest_distance(kind) else value >= bound


def _believable_condition(believable: Mapping[activity_streams_constants.EffortKind, float]) -> ColumnElement[bool]:
    """Match the stored efforts of some kinds that are believed: none better than the best believable value.

    Args:
        believable: For each kind read, the fewest seconds of a distance or the most watts of a power window.

    Returns:
        The condition; an effort of another kind does not match.
    """
    efforts = activity_streams_models.ActivityBestEffort
    return or_(
        *(
            and_(
                efforts.kind == kind.stored,
                efforts.value >= best if _is_fastest_distance(kind) else efforts.value <= best,
            )
            for kind, best in believable.items()
        )
    )


def _counting_efforts(selections: Sequence[activity_streams_contracts.BestEffortSelection]) -> Subquery:
    """Return the efforts that count in some selections, with the activity of each.

    Args:
        selections: The activities and kinds of each; the kinds of one are not in another.

    Returns:
        A subquery of ``selection`` (its place among those given), ``kind``, ``value``, ``start_offset_ms``,
        ``end_offset_ms``, ``activity_id``, ``user_id``, ``start_time``, ``visible_start`` and ``timezone``.
    """
    efforts = activity_streams_models.ActivityBestEffort
    selected = []
    for index, selection in enumerate(selections):
        activities = selection.activities.subquery()
        selected.append(
            select(
                literal(index).label("selection"),
                efforts.kind,
                efforts.value,
                efforts.start_offset_ms,
                efforts.end_offset_ms,
                activities.c.activity_id,
                activities.c.user_id,
                activities.c.start_time,
                activities.c.visible_start,
                activities.c.timezone,
            )
            .join(activities, activities.c.activity_id == efforts.activity_id)
            .where(_believable_condition(selection.believable))
        )
    return union_all(*selected).subquery()


def _to_activity_best_effort(row: Row[*tuple[Any, ...]]) -> activity_streams_contracts.ActivityBestEffort:
    """Read one row of the counting efforts.

    Args:
        row: The row.

    Returns:
        The effort and its activity.
    """
    return activity_streams_contracts.ActivityBestEffort(
        kind=activity_streams_constants.EffortKind.from_stored(row.kind),
        value=row.value,
        activity_id=row.activity_id,
        start_time=row.start_time,
        visible_start=row.visible_start,
        timezone=row.timezone,
    )


def list_best_efforts(
    activity_id: uuid.UUID, believable: Mapping[activity_streams_constants.EffortKind, float], db: Session
) -> list[activity_streams_contracts.BestEffort]:
    """Return the believable best efforts an activity holds of some kinds.

    Performs no access check: whether the caller may read the activity is decided before this is reached.

    Args:
        activity_id: The activity.
        believable: For each kind read, the fewest seconds of a distance or the most watts of a power window.
        db: Database session.

    Returns:
        The efforts, at most one of each kind, in no particular order.
    """
    if not believable:
        return []
    efforts = activity_streams_models.ActivityBestEffort
    stmt = select(efforts).where(efforts.activity_id == activity_id, _believable_condition(believable))
    return [
        activity_streams_contracts.BestEffort(
            kind=activity_streams_constants.EffortKind.from_stored(row.kind),
            value=row.value,
            start_offset_ms=row.start_offset_ms,
            end_offset_ms=row.end_offset_ms,
        )
        for row in db.scalars(stmt)
    ]


def list_top_best_efforts(
    selections: Sequence[activity_streams_contracts.BestEffortSelection], db: Session, *, limit: int
) -> list[activity_streams_contracts.ActivityBestEffort]:
    """Return the best efforts of every kind of some selections, ranked in one statement.

    An effort that does not count is left out before the ranking. Equal values rank the earlier activity first, by the
    ``visible_start`` of the selection and then the activity id.

    Args:
        selections: The activities and kinds of each; the kinds of one are not in another.
        db: Database session.
        limit: How many places each kind has.

    Returns:
        The efforts of each kind together, best first.
    """
    if not selections:
        return []
    counted = _counting_efforts(selections)
    distances = [kind.stored for kind in activity_streams_constants.EFFORT_DISTANCE_METERS]
    # One ascending key for both: the fewest seconds and the most watts.
    score = case((counted.c.kind.in_(distances), counted.c.value), else_=-counted.c.value)
    place = func.row_number().over(
        partition_by=counted.c.kind, order_by=(score, counted.c.visible_start, counted.c.activity_id)
    )
    ranked = select(counted, place.label("place")).subquery()
    stmt = select(ranked).where(ranked.c.place <= limit).order_by(ranked.c.kind, ranked.c.place)
    return [_to_activity_best_effort(row) for row in db.execute(stmt)]


def list_best_effort_places(
    selections: Sequence[activity_streams_contracts.BestEffortSelection],
    activity_ids: Collection[uuid.UUID],
    db: Session,
    *,
    limit: int,
) -> list[list[activity_streams_contracts.BestEffortPlace]]:
    """Return the places the efforts of some activities took when they were set, in one statement.

    An effort is ranked among those of its kind, in its selection, from the activities of the same owner that started
    before. One of them that is as good ranks ahead.

    Args:
        selections: The activities and kinds of each.
        activity_ids: The activities whose efforts to place.
        db: Database session.
        limit: How many places each kind has.

    Returns:
        The places taken in each selection, in the order given.
    """
    places: list[list[activity_streams_contracts.BestEffortPlace]] = [[] for _ in selections]
    if not selections:
        return places
    placed, earlier = _counting_efforts(selections), _counting_efforts(selections)
    distances = [kind.stored for kind in activity_streams_constants.EFFORT_DISTANCE_METERS]
    ahead = (
        select(literal(1))
        .where(
            earlier.c.selection == placed.c.selection,
            earlier.c.user_id == placed.c.user_id,
            earlier.c.kind == placed.c.kind,
            tuple_(earlier.c.start_time, earlier.c.activity_id) < tuple_(placed.c.start_time, placed.c.activity_id),
            case(
                (placed.c.kind.in_(distances), earlier.c.value <= placed.c.value),
                else_=earlier.c.value >= placed.c.value,
            ),
        )
        .limit(limit)
        .correlate(placed)
        .subquery()
    )
    # Lateral, so that the count is made once for both the filter and the place.
    counted = select(func.count().label("ahead")).select_from(ahead).lateral()
    stmt = (
        select(placed, counted.c.ahead)
        .join(counted, true())
        .where(placed.c.activity_id.in_(activity_ids), counted.c.ahead < limit)
    )
    for row in db.execute(stmt):
        places[row.selection].append(
            activity_streams_contracts.BestEffortPlace(
                kind=activity_streams_constants.EffortKind.from_stored(row.kind),
                value=row.value,
                activity_id=row.activity_id,
                place=row.ahead + 1,
                start_offset_ms=row.start_offset_ms,
                end_offset_ms=row.end_offset_ms,
            )
        )
    return places


def list_best_effort_history(
    selection: activity_streams_contracts.BestEffortSelection,
    db: Session,
    *,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
) -> list[activity_streams_contracts.ActivityBestEffort]:
    """Return one keyset slice of the counting efforts of a selection, newest activity first.

    Args:
        selection: The activities and the one kind read.
        db: Database session.
        after: The start and id of the last activity of the slice before, or ``None`` for the first slice.
        limit: Maximum number of efforts.

    Returns:
        The efforts, by the start of their activity and then its id, both descending.
    """
    counted = _counting_efforts([selection])
    stmt = select(counted)
    if after is not None:
        stmt = stmt.where(tuple_(counted.c.start_time, counted.c.activity_id) < tuple_(*after))
    stmt = stmt.order_by(counted.c.start_time.desc(), counted.c.activity_id.desc()).limit(limit)
    return [_to_activity_best_effort(row) for row in db.execute(stmt)]


def lock_samples_missing_best_efforts(activity_id: uuid.UUID, db: Session) -> bool:
    """Lock an activity's samples row against deletion while its best efforts are computed, if it has none stored.

    Args:
        activity_id: The activity.
        db: Database session; the lock is held until its transaction ends.

    Returns:
        Whether the samples are stored and have no best efforts.
    """
    efforts = activity_streams_models.ActivityBestEffort
    samples = activity_streams_models.ActivitySamples
    return _lock_samples(activity_id, ~exists().where(efforts.activity_id == samples.activity_id), db)


def get_activities_positions(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> dict[uuid.UUID, tuple[list[int], list[float | None], list[float | None]]]:
    """Get the position columns of several activities' samples in one query, and nothing else.

    Performs no access check: which activities the caller may read is decided before this is reached. The offsets are
    read along with the positions so a caller keeping a stretch of the samples can tell which ones fall in it.

    Args:
        activity_ids: The activities to read, already scoped to the caller.
        db: Database session.

    Returns:
        ``(offsets, latitudes, longitudes)`` by activity identifier, the three aligned as stored; an activity without
        positioned samples is absent.
    """
    if not activity_ids:
        return {}
    model = activity_streams_models.ActivitySamples
    stmt = select(model.activity_id, model.offsets_ms, model.latitude, model.longitude).where(
        model.activity_id.in_(activity_ids), model.latitude.is_not(None)
    )
    return {row.activity_id: (row.offsets_ms, row.latitude, row.longitude) for row in db.execute(stmt)}


def get_route_reaches(activity_ids: list[uuid.UUID], db: Session) -> dict[uuid.UUID, tuple[tuple[float, float], ...]]:
    """Get how far the positions of several activities' samples reach, in one query that returns no samples.

    Performs no access check: which activities the caller may read is decided before this is reached.

    Args:
        activity_ids: The activities to read, already scoped to the caller.
        db: Database session.

    Returns:
        By activity identifier, the ``(latitude, longitude)`` of the first positioned sample, of the south-west and
        the north-east corner of the box around them all, and of the last one; of the only one when there is one. An
        activity without positioned samples is absent.
    """
    if not activity_ids:
        return {}
    model = activity_streams_models.ActivitySamples
    sample = (
        func.unnest(model.latitude, model.longitude)
        .table_valued(column("latitude", Float), column("longitude", Float), with_ordinality="position")
        .render_derived(name="sample")
    )
    reach = (
        select(
            func.min(sample.c.latitude).label("south"),
            func.min(sample.c.longitude).label("west"),
            func.max(sample.c.latitude).label("north"),
            func.max(sample.c.longitude).label("east"),
            func.min(sample.c.position).label("first"),
            func.max(sample.c.position).label("last"),
        )
        .where(sample.c.latitude.is_not(None), sample.c.longitude.is_not(None))
        .lateral()
    )
    stmt = (
        select(
            model.activity_id,
            reach,
            model.latitude[reach.c.first].label("first_latitude"),
            model.longitude[reach.c.first].label("first_longitude"),
            model.latitude[reach.c.last].label("last_latitude"),
            model.longitude[reach.c.last].label("last_longitude"),
        )
        .join(reach, true())
        .where(model.activity_id.in_(activity_ids), reach.c.first.is_not(None))
    )
    reaches: dict[uuid.UUID, tuple[tuple[float, float], ...]] = {}
    for row in db.execute(stmt):
        first = (row.first_latitude, row.first_longitude)
        reaches[row.activity_id] = (
            (first,)
            if row.first == row.last
            else (first, (row.south, row.west), (row.north, row.east), (row.last_latitude, row.last_longitude))
        )
    return reaches


def get_positions_at(offsets_ms: Mapping[uuid.UUID, int], db: Session) -> dict[uuid.UUID, tuple[float, float]]:
    """Get where several activities were at a moment of each, in one query that returns no samples.

    Performs no access check: which activities the caller may read is decided before this is reached.

    Args:
        offsets_ms: The moment of each activity to read, in milliseconds from its start.
        db: Database session.

    Returns:
        By activity identifier, the ``(latitude, longitude)`` of the positioned sample closest in time, the earlier
        of two; an activity without positioned samples is absent.
    """
    if not offsets_ms:
        return {}
    model = activity_streams_models.ActivitySamples
    moment = (
        func.unnest(
            literal(list(offsets_ms), ARRAY(Uuid)),
            literal(list(offsets_ms.values()), ARRAY(Integer)),
        )
        .table_valued(column("activity_id", Uuid), column("offset_ms", Integer))
        .render_derived(name="moment")
    )
    sample = (
        func.unnest(model.offsets_ms, model.latitude, model.longitude)
        .table_valued(
            column("offset_ms", Integer),
            column("latitude", Float),
            column("longitude", Float),
            with_ordinality="position",
        )
        .render_derived(name="sample")
    )
    closest = (
        select(sample.c.latitude, sample.c.longitude)
        .where(sample.c.latitude.is_not(None), sample.c.longitude.is_not(None))
        .order_by(func.abs(sample.c.offset_ms - moment.c.offset_ms), sample.c.position)
        .limit(1)
        .lateral()
    )
    stmt = (
        select(model.activity_id, closest).join(moment, moment.c.activity_id == model.activity_id).join(closest, true())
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


def delete_heatmap_track(activity_id: uuid.UUID, db: Session) -> None:
    """Stage the removal of an activity's heatmap track and flush; the caller commits.

    Args:
        activity_id: The activity whose track was derived from samples that no longer describe it.
        db: Database session.
    """
    db.execute(
        delete(activity_streams_models.ActivityHeatmapTrack).where(
            activity_streams_models.ActivityHeatmapTrack.activity_id == activity_id
        )
    )
    db.flush()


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
    activity_ids: Select[uuid.UUID],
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
        activity_ids: A query for the ids of the activities to aggregate, already scoped to the caller.
        zoom: The zoom of the grid.
        min_x: First column of the box.
        max_x: Last column of the box.
        min_y: First row of the box.
        max_y: Last row of the box.
        db: Database session.

    Returns:
        The cells of the box with at least one activity through them, in no particular order.
    """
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


def get_heatmap_extent(activity_ids: Select[uuid.UUID], db: Session) -> tuple[int, int, int, int] | None:
    """Return the box holding every cell of several activities' heatmap tracks.

    Performs no access check: which activities count is decided before this is reached.

    Args:
        activity_ids: A query for the ids of the activities, already scoped to the caller.
        db: Database session.

    Returns:
        ``(min_x, max_x, min_y, max_y)`` in cells of the ``HEATMAP_MAX_GRID_ZOOM`` grid, or ``None`` when no track has
        a cell.
    """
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
    stmt = select(model.activity_id, model.track_overview).where(*_with_overview(activity_ids))
    return [
        activity_streams_contracts.TrackOverview(activity_id=activity_id, track=track)
        for activity_id, track in db.execute(stmt).all()
        if track
    ]


def list_ids_with_track_overview(activity_ids: list[uuid.UUID], db: Session) -> list[uuid.UUID]:
    """Return which of the given activities have a drawable track overview, without reading any.

    Performs no access check, as :func:`get_track_overviews`.

    Args:
        activity_ids: The activities to look up, one slice already scoped to the caller.
        db: Database session.

    Returns:
        The ids of those that have one, in no particular order.
    """
    if not activity_ids:
        return []
    model = activity_streams_models.ActivitySamples
    return list(db.scalars(select(model.activity_id).where(*_with_overview(activity_ids))))


def _with_overview(activity_ids: list[uuid.UUID]) -> list[ColumnElement[bool]]:
    """Return the conditions of the samples of the given activities that have a line to draw.

    Args:
        activity_ids: The activities to match.

    Returns:
        The conditions, for a ``where``.
    """
    model = activity_streams_models.ActivitySamples
    return [model.activity_id.in_(activity_ids), model.track_overview.is_not(None), model.track_overview != ""]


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


def get_track_overview(activity_id: uuid.UUID, db: Session) -> str | None:
    """Return the stored track overview of an activity's samples, or ``None`` when there are no samples.

    Args:
        activity_id: The activity whose samples hold the overview.
        db: Database session.

    Returns:
        The stored overview, or ``None`` when the samples row is absent.
    """
    return db.scalar(
        select(activity_streams_models.ActivitySamples.track_overview).where(
            activity_streams_models.ActivitySamples.activity_id == activity_id
        )
    )


def set_track_overview(activity_id: uuid.UUID, overview: str, expected: str | None, db: Session) -> bool:
    """Stage an activity's track overview when its samples still hold the expected one; the caller commits.

    Args:
        activity_id: The activity whose overview changes.
        overview: The overview computed from its kept samples.
        expected: The overview read before the trim changed its samples.
        db: Database session.

    Returns:
        Whether the samples still held the expected overview.
    """
    model = activity_streams_models.ActivitySamples
    rowcount = core_database.rowcount(
        db,
        update(model)
        .where(model.activity_id == activity_id, model.track_overview == expected)
        .values(track_overview=overview),
    )
    db.flush()
    return rowcount == 1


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
