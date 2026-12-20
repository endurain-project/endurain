"""Public persistence and derivation operations for activity streams."""

import uuid
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import datetime
from typing import Any

from pydantic import InstanceOf, TypeAdapter
from sqlalchemy.orm import Session

import core.pagination as core_pagination
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.crud as activity_streams_crud
import modules.activities.activity_streams.effort as activity_streams_effort
import modules.activities.activity_streams.heatmap as activity_streams_heatmap
import modules.activities.activity_streams.samples as activity_streams_samples
import modules.activities.activity_streams.schema as activity_streams_schema
import modules.activities.activity_streams.service as activity_streams_service
import modules.activities.contributors as activities_contributors
import modules.users.users_profile.contracts as users_profile_contracts

#: The parsed samples.
_SAMPLES_PAYLOAD: TypeAdapter[activity_streams_contracts.ParsedSamples] = TypeAdapter(
    InstanceOf[activity_streams_contracts.ParsedSamples]
)


def _store_samples(activity_id: uuid.UUID, samples: activity_streams_contracts.ParsedSamples, db: Session) -> None:
    """Stage an activity's samples and the heatmap track derived from their positions; the caller commits.

    Every writer of samples goes through here, so a stored samples row with positions always has its track. The track
    is deleted with the samples, by the foreign key.

    Args:
        activity_id: ID of the activity.
        samples: The validated samples.
        db: Database session.
    """
    activity_streams_crud.create_activity_samples(activity_id, samples, db)
    track = activity_streams_heatmap.build_track(samples.latitude, samples.longitude)
    if track is not None:
        activity_streams_crud.create_heatmap_track(activity_id, track, db)


def _persist_samples(
    data: object,
    activity: activity_schema.ActivityRead,
    db: Session,
) -> None:
    """Validate and persist parsed samples through the ingestion contract.

    Args:
        data: The parsed component payload.
        activity: The newly created parent activity.
        db: Database session.

    Raises:
        ValidationError: When the parser handed something other than parsed samples, before anything is staged.
    """
    _store_samples(activity.id, _SAMPLES_PAYLOAD.validate_python(data), db)


def _clear_samples(activity_id: uuid.UUID, db: Session) -> None:
    """Stage the removal of an activity's samples and of the old waypoint streams it may still have.

    A reprocess stores the samples again, so a stream stored before v0.22 must not outlive it.

    Args:
        activity_id: ID of the activity.
        db: Database session.
    """
    activity_streams_crud.delete_activity_samples(activity_id, db)
    activity_streams_crud.delete_activity_streams(activity_id, db)


def samples_ingestion_contributor() -> activities_contributors.ActivityIngestionContributor:
    """Return the activity-samples ingestion contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.ActivityIngestionContributor(
        key="samples",
        persist=_persist_samples,
        clear=_clear_samples,
    )


def _legacy_samples_of(
    activity_ids: list[uuid.UUID], db: Session
) -> dict[uuid.UUID, activity_streams_contracts.ParsedSamples]:
    """Convert the old waypoint streams of activities to samples, without persisting them.

    Args:
        activity_ids: IDs of the activities to read, already scoped to the caller.
        db: Database session.

    Returns:
        The samples by activity ID; an activity with no old stream holding a value is absent.
    """
    converted: dict[uuid.UUID, activity_streams_contracts.ParsedSamples] = {}
    for activity_id in activity_ids:
        streams = activity_streams_crud.get_activity_streams(activity_id, db)
        activity = activity_integration.get_activity(activity_id, db) if streams else None
        if activity is None or activity.start_time is None:
            continue
        samples = activity_streams_samples.samples_from_streams(streams, activity.start_time)
        if samples is not None:
            converted[activity_id] = samples
    return converted


def convert_legacy_streams(activity_id: uuid.UUID, db: Session) -> bool:
    """Stage the conversion of an activity's old waypoint streams to its samples row, and delete the old streams.

    For an activity no reprocess rewrote, whose streams are all it has: no file, an unreadable one, or none that
    holds its session. The activity is locked first, so a recompute that stores samples at the same time is waited
    for, and an activity that already has samples only loses its old streams. Streams that hold no sample are deleted
    too, as a read of them yields nothing. The activity takes the first positioned sample as its start point when it
    has none, which is what the thumbnail and location backfills look for. The caller commits.

    Args:
        activity_id: ID of the activity.
        db: Database session.

    Returns:
        ``True`` when the activity had old streams and they were deleted.
    """
    if not activity_integration.lock_activity(activity_id, db):
        return False
    streams = activity_streams_crud.get_activity_streams(activity_id, db)
    if not streams:
        return False
    activity = activity_integration.get_activity(activity_id, db)
    if activity is not None and activity.start_time is not None:
        samples = activity_streams_crud.get_activity_samples(activity_id, db)
        if samples is None:
            samples = activity_streams_samples.samples_from_streams(streams, activity.start_time)
            if samples is not None:
                _store_samples(activity_id, samples, db)
        if samples is not None:
            _set_start_point_from(activity_id, samples, db)
    activity_streams_crud.delete_activity_streams(activity_id, db)
    return True


def _set_start_point_from(
    activity_id: uuid.UUID, samples: activity_streams_contracts.ParsedSamples, db: Session
) -> None:
    """Stage the first positioned sample as the start point of an activity that has none; the caller commits.

    Args:
        activity_id: The activity.
        samples: Its samples.
        db: Database session.
    """
    start = activity_streams_samples.route_of(samples.latitude, samples.longitude)[:1]
    if start:
        activity_integration.set_start_point(activity_id, start[0][0], start[0][1], db)


def _samples_for_activities(
    activity_ids: list[uuid.UUID], db: Session
) -> dict[uuid.UUID, activity_streams_contracts.ParsedSamples]:
    """Return the samples of several activities, converting the old streams of those with no samples row.

    Activities stored before v0.22 have only old streams until the reprocess converts them.

    Args:
        activity_ids: IDs of the activities to read, already scoped to the caller.
        db: Database session.

    Returns:
        The samples by activity ID; an activity with none is absent.
    """
    stored = activity_streams_crud.get_activities_samples(activity_ids, db)
    return stored | _legacy_samples_of([activity_id for activity_id in activity_ids if activity_id not in stored], db)


def _list_samples_for_activities(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> list[activity_streams_schema.ActivitySamplesArchive]:
    """Return the samples of activity IDs already scoped by the caller, as archive records.

    Args:
        activity_ids: IDs of the activities to read.
        db: Database session.

    Returns:
        One record per activity that has samples.
    """
    return [
        activity_streams_schema.ActivitySamplesArchive(activity_id=activity_id, **asdict(samples))
        for activity_id, samples in _samples_for_activities(activity_ids, db).items()
    ]


def _restore_samples_records(
    records: list[dict[str, Any]],
    original_activity_id: uuid.UUID,
    new_activity: activity_schema.ActivityRead,
    db: Session,
) -> int:
    """Validate and restore the archived samples of one activity.

    Args:
        records: Profile records to restore.
        original_activity_id: The activity id the records were exported under.
        new_activity: The activity the records are restored onto.
        db: Database session.

    Returns:
        The number of records restored.

    Raises:
        ValidationError: When a record is not valid samples.
    """
    for record in records:
        if users_profile_contracts.archived_id(record.get("activity_id")) != original_activity_id:
            continue
        data = dict(record)
        data["activity_id"] = new_activity.id
        samples = activity_streams_schema.ActivitySamplesArchive.model_validate(data).to_samples()
        _store_samples(new_activity.id, samples, db)
        _set_start_point_from(new_activity.id, samples, db)
        return 1
    return 0


def _restore_legacy_stream_records(
    records: list[dict[str, Any]],
    original_activity_id: uuid.UUID,
    new_activity: activity_schema.ActivityRead,
    db: Session,
) -> int:
    """Validate the old waypoint stream records of one activity and restore them as samples.

    An archive written before v0.22 carries the streams of an activity as one record per type.

    Args:
        records: Profile records to restore.
        original_activity_id: The activity id the records were exported under.
        new_activity: The activity the records are restored onto.
        db: Database session.

    Returns:
        The number of stream records read.

    Raises:
        ValidationError: When a record is not a valid stream.
    """
    streams: list[activity_streams_schema.ActivityStreamsBase] = []
    for record in records:
        if users_profile_contracts.archived_id(record.get("activity_id")) != original_activity_id:
            continue
        data = dict(record)
        data.pop("id", None)
        # Archives written while zones were stored carry them; they are computed when the streams are served.
        data.pop("zone_percentages", None)
        data["activity_id"] = new_activity.id
        streams.append(activity_streams_schema.ActivityStreamsBase.model_validate(data))

    if new_activity.start_time is not None:
        samples = activity_streams_samples.samples_from_streams(streams, new_activity.start_time)
        if samples is not None:
            _store_samples(new_activity.id, samples, db)
            _set_start_point_from(new_activity.id, samples, db)
    return len(streams)


def profile_contributor() -> activities_contributors.ProfileActivityContributor:
    """Return the activity-samples profile contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.ProfileActivityContributor(
        key="samples",
        archive_path="data/activity_samples.json",
        count_key="activity_samples",
        split=True,
        export=_list_samples_for_activities,
        restore=_restore_samples_records,
    )


def legacy_profile_contributor() -> activities_contributors.ProfileActivityContributor:
    """Return the contribution that reads the streams of an archive written before v0.22.

    It only restores: the export writes samples.

    Returns:
        The contributor.
    """
    return activities_contributors.ProfileActivityContributor(
        key="streams",
        archive_path="data/activity_streams.json",
        count_key="activity_streams",
        split=True,
        export=None,
        restore=_restore_legacy_stream_records,
    )


def _routes(
    activity_ids: list[uuid.UUID],
    own_routes: Callable[[list[uuid.UUID]], dict[uuid.UUID, list[tuple[float, float]]]],
    db: Session,
) -> dict[uuid.UUID, list[activity_streams_contracts.RouteLine]]:
    """Return the route of several activities as lines, a multisport activity's being one line per leg.

    A multisport activity has no samples of its own: its route is one line per leg, each in the leg's sport, in start
    order. A leg without a position adds no line, and neither does a leg that is live Strava API data: the multisport
    activity's thumbnail is shown to whoever may see it, and such a leg only to its owner.

    Args:
        activity_ids: IDs of the activities to read.
        own_routes: Reads the route of each activity and leg from its own samples.
        db: Database session.

    Returns:
        The route lines by activity ID; an activity with no line is absent.
    """
    legs = activity_integration.get_leg_ids_by_parent(activity_ids, db, without_live_strava=True)
    all_ids = [*activity_ids, *(leg_id for leg_ids in legs.values() for leg_id in leg_ids)]
    own = own_routes(all_ids)
    types = activity_integration.get_types_of_activities(all_ids, db)
    routes: dict[uuid.UUID, list[activity_streams_contracts.RouteLine]] = {}
    for activity_id in activity_ids:
        lines = [
            activity_streams_contracts.RouteLine(activity_type=types[line_id], points=tuple(own[line_id]))
            for line_id in legs.get(activity_id, [activity_id])
            if own.get(line_id) and line_id in types
        ]
        if lines:
            routes[activity_id] = lines
    return routes


def get_routes_for_activities(
    activity_ids: list[uuid.UUID], db: Session
) -> dict[uuid.UUID, list[activity_streams_contracts.RouteLine]]:
    """Return the route of several activities from their samples' positions, with one query that reads only those.

    A route line is the ``(latitude, longitude)`` of the samples that have a position, in order, in the sport they
    were recorded in. A multisport activity has no samples of its own, so its route is one line per leg, each in the
    leg's sport, in the legs' start order; a leg without a position or that is live Strava API data adds no line. An
    activity with no line is absent from the result.

    Args:
        activity_ids: IDs of the activities to read.
        db: Database session.

    Returns:
        The route lines by activity ID.
    """

    def own_routes(ids: list[uuid.UUID]) -> dict[uuid.UUID, list[tuple[float, float]]]:
        return {
            activity_id: activity_streams_samples.route_of(latitudes, longitudes)
            for activity_id, (latitudes, longitudes) in activity_streams_crud.get_activities_positions(ids, db).items()
        }

    return _routes(activity_ids, own_routes, db)


def get_routes_for_reprocess(
    activity_ids: list[uuid.UUID], db: Session
) -> dict[uuid.UUID, list[activity_streams_contracts.RouteLine]]:
    """Return the routes of several activities, from their old streams when they have no samples yet.

    The routes are those of :func:`get_routes_for_activities`. The reprocess compares an activity's route before and
    after, and an activity stored before v0.22 has only old streams until the reprocess converts it.

    Args:
        activity_ids: IDs of the activities to read.
        db: Database session.

    Returns:
        The route lines by activity ID.
    """

    def own_routes(ids: list[uuid.UUID]) -> dict[uuid.UUID, list[tuple[float, float]]]:
        return {
            activity_id: activity_streams_samples.route_of(samples.latitude, samples.longitude)
            for activity_id, samples in _samples_for_activities(ids, db).items()
        }

    return _routes(activity_ids, own_routes, db)


def get_samples(activity: activity_schema.ActivityRead, db: Session) -> activity_streams_contracts.ParsedSamples | None:
    """Return an activity's samples, unmasked, for a caller that has already decided the requester owns it.

    An activity stored before v0.22 that the reprocess has not converted yet has its old waypoint streams converted,
    without persisting the result.

    Args:
        activity: The activity.
        db: Database session.

    Returns:
        The samples, or ``None`` when the activity has none.
    """
    return activity_streams_service.stored_samples_of(activity, db)


def training_effort_of(
    activity: activity_schema.ActivityRead, db: Session
) -> activity_streams_contracts.TrainingEffort | None:
    """Return what an activity's samples say about how hard it was, whatever the athlete's thresholds.

    An activity stored before v0.22 that the reprocess has not converted yet has its old waypoint streams converted,
    without persisting the result; its effort has no ``samples_stored_at``.

    Args:
        activity: The activity.
        db: Database session.

    Returns:
        The effort, carrying when the samples it was computed from were stored; empty when the samples hold no
        heart-rate time or moving speed; ``None`` when the activity has no samples.
    """
    # The stamp is read first: samples replaced in between leave a stamp older than them, so the effort reads as stale
    # and is settled again, never the reverse.
    stored_at = activity_streams_crud.get_samples_stored_at(activity.id, db)
    samples = activity_streams_service.stored_samples_of(activity, db)
    if samples is None:
        return None
    on_foot = activity_constants.is_step_cadence_type(activity.activity_type.stored)
    return replace(activity_streams_effort.effort_of(samples, on_foot=on_foot), samples_stored_at=stored_at)


def list_samples_stamps(
    db: Session, *, after_id: uuid.UUID | None = None, limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE
) -> list[tuple[uuid.UUID, datetime]]:
    """Return one id-ordered page of the activities that have a samples row, with when each was stored.

    Args:
        db: Database session.
        after_id: Return only activities with an id greater than this.
        limit: Maximum number of pairs to return.

    Returns:
        ``(activity_id, stored_at)`` pairs; an effort computed from the samples has the same ``stored_at`` until they
        are replaced.
    """
    return activity_streams_crud.list_samples_stamps(db, after_id=after_id, limit=limit)


def count_activities_with_samples(db: Session, *, after_id: uuid.UUID | None = None) -> int:
    """Count the activities that have a samples row.

    Args:
        db: Database session.
        after_id: Count only activities with an id greater than this.

    Returns:
        How many there are.
    """
    return activity_streams_crud.count_activities_with_samples(db, after_id=after_id)


def get_peaks(activity_ids: list[uuid.UUID], db: Session) -> dict[uuid.UUID, activity_streams_contracts.ActivityPeaks]:
    """Return the peaks of several activities' samples, for the training threshold detection.

    Performs no access check: which activities the caller may read is decided before this is reached.

    Args:
        activity_ids: IDs of the activities to read, already scoped to the caller.
        db: Database session.

    Returns:
        The peaks by activity ID; an activity without samples is absent.
    """
    return activity_streams_crud.get_activities_peaks(activity_ids, db)
