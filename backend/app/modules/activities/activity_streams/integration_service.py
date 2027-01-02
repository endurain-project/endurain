"""Public persistence and derivation operations for activity streams."""

import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import asdict, replace
from datetime import datetime
from typing import Any

from pydantic import InstanceOf, TypeAdapter
from sqlalchemy.orm import Session

import core.pagination as core_pagination
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.crud as activity_streams_crud
import modules.activities.activity_streams.effort as activity_streams_effort
import modules.activities.activity_streams.heatmap as activity_streams_heatmap
import modules.activities.activity_streams.peaks as activity_streams_peaks
import modules.activities.activity_streams.samples as activity_streams_samples
import modules.activities.activity_streams.schema as activity_streams_schema
import modules.activities.activity_streams.service as activity_streams_service
import modules.activities.activity_streams.track_overview as activity_streams_track_overview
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
    """Stage the removal of an activity's samples.

    Args:
        activity_id: ID of the activity.
        db: Database session.
    """
    activity_streams_crud.delete_activity_samples(activity_id, db)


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


def _set_start_point_from(
    activity_id: uuid.UUID, samples: activity_streams_contracts.ParsedSamples, db: Session
) -> None:
    """Stage the first positioned sample as the start point of an activity that has none; the caller commits.

    The kept stretch's first position, which is where the activity's route begins when a trim cut into its recording.

    Args:
        activity_id: The activity.
        samples: Its samples.
        db: Database session.
    """
    window = activity_integration.get_trim_windows([activity_id], db).get(activity_id)
    latitudes, longitudes = activity_streams_samples.kept_positions(
        samples.offsets_ms, samples.latitude, samples.longitude, window
    )
    start = activity_streams_samples.route_of(latitudes, longitudes)[:1]
    if start:
        activity_integration.set_start_point(activity_id, start[0][0], start[0][1], db)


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
        for activity_id, samples in activity_streams_crud.get_activities_samples(activity_ids, db).items()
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

    def read_points(ids: list[uuid.UUID]) -> dict[uuid.UUID, list[tuple[float, float]]]:
        """Return the points of the kept stretches of the routes of some activities.

        Args:
            ids: IDs of the activities.

        Returns:
            The points by activity ID.
        """
        windows = activity_integration.get_trim_windows(ids, db)
        return {
            activity_id: activity_streams_samples.route_of(
                *activity_streams_samples.kept_positions(offsets, latitudes, longitudes, windows.get(activity_id))
            )
            for activity_id, (offsets, latitudes, longitudes) in activity_streams_crud.get_activities_positions(
                ids, db
            ).items()
        }

    routes = _route_lines(activity_ids, read_points, db)
    return {activity_id: list(lines.values()) for activity_id, lines in routes.items()}


def outline_routes(
    moments: Mapping[uuid.UUID, tuple[uuid.UUID, int]], db: Session
) -> dict[uuid.UUID, activity_streams_contracts.RouteOutline]:
    """Return how far the route of several activities reaches and where their athlete was at a moment of each.

    The routes are those of ``get_routes_for_activities``, reduced in the database, so no samples are read.

    Args:
        moments: For each activity, the moment to find: the activity that was recording, itself or one of its legs,
            and the milliseconds from the start of that one.
        db: Database session.

    Returns:
        The outlines by activity ID, with the point of the sample closest to the moment that has a position; an
        activity without a route, or whose route leaves out the leg that was recording, is absent.
    """
    routes = _route_lines(list(moments), lambda ids: activity_streams_crud.get_route_reaches(ids, db), db)
    on_route = {
        activity_id: moments[activity_id] for activity_id, lines in routes.items() if moments[activity_id][0] in lines
    }
    points = activity_streams_crud.get_positions_at(dict(on_route.values()), db)
    return {
        activity_id: activity_streams_contracts.RouteOutline(
            lines=tuple(routes[activity_id].values()), point=points[line_id]
        )
        for activity_id, (line_id, _) in on_route.items()
    }


def _route_lines(
    activity_ids: list[uuid.UUID],
    read_points: Callable[[list[uuid.UUID]], Mapping[uuid.UUID, Sequence[tuple[float, float]]]],
    db: Session,
) -> dict[uuid.UUID, dict[uuid.UUID, activity_streams_contracts.RouteLine]]:
    """Return the route lines of several activities, by the activity or leg each is from.

    Args:
        activity_ids: IDs of the activities to read.
        read_points: Reads the points of the line of several activities; one without a position has none.
        db: Database session.

    Returns:
        For each activity with a route, its lines in the legs' start order.
    """
    # A live Strava leg is shown to its owner only, and a multisport activity's thumbnail to whoever may see it.
    legs = activity_integration.get_leg_ids_by_parent(activity_ids, db, without_live_strava=True)
    all_ids = [*activity_ids, *(leg_id for leg_ids in legs.values() for leg_id in leg_ids)]
    points = read_points(all_ids)
    types = activity_integration.get_types_of_activities(all_ids, db)
    routes: dict[uuid.UUID, dict[uuid.UUID, activity_streams_contracts.RouteLine]] = {}
    for activity_id in activity_ids:
        lines = {
            line_id: activity_streams_contracts.RouteLine(activity_type=types[line_id], points=tuple(points[line_id]))
            for line_id in legs.get(activity_id, [activity_id])
            if points.get(line_id) and line_id in types
        }
        if lines:
            routes[activity_id] = lines
    return routes


def get_samples(activity: activity_schema.ActivityRead, db: Session) -> activity_streams_contracts.ParsedSamples | None:
    """Return an activity's samples, unmasked, for a caller that has already decided the requester owns it.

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
    samples = activity_streams_crud.get_activity_samples(activity.id, db)
    if samples is None:
        return None
    if activity.trim_start_ms is not None and activity.trim_end_ms is not None:
        kept = activity_streams_samples.retained_samples(
            samples, keep_from_ms=activity.trim_start_ms, keep_to_ms=activity.trim_end_ms
        )
        if kept is None:
            return None
        samples = kept
    on_foot = activity_constants.is_step_cadence_type(activity.activity_type.stored)
    window = (
        None
        if activity.trim_start_ms is None or activity.trim_end_ms is None
        else (activity.trim_start_ms, activity.trim_end_ms)
    )
    return replace(
        activity_streams_effort.effort_of(samples, on_foot=on_foot),
        samples_stored_at=stored_at,
        trim_window=window,
    )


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
    return activity_streams_crud.list_best_efforts(activity_id, believable, db)


def list_top_best_efforts(
    selections: Sequence[activity_streams_contracts.BestEffortSelection], db: Session, *, limit: int
) -> list[activity_streams_contracts.ActivityBestEffort]:
    """Return the best efforts of every kind of some selections, ranked in one statement.

    Args:
        selections: The activities, scoped to what the caller may see, and the kinds of each.
        db: Database session.
        limit: How many places each kind has.

    Returns:
        The efforts of each kind together, best first; equal values rank the earlier activity first.
    """
    return activity_streams_crud.list_top_best_efforts(selections, db, limit=limit)


def list_best_effort_places(
    selections: Sequence[activity_streams_contracts.BestEffortSelection],
    activity_ids: Collection[uuid.UUID],
    db: Session,
    *,
    limit: int,
) -> list[list[activity_streams_contracts.BestEffortPlace]]:
    """Return the places the efforts of some activities took when they were set, in one statement.

    Args:
        selections: The activities, scoped to what the caller may see, and the kinds of each.
        activity_ids: The activities whose efforts to place.
        db: Database session.
        limit: How many places each kind has.

    Returns:
        The places taken in each selection, in the order given; an earlier effort that is as good ranks ahead.
    """
    return activity_streams_crud.list_best_effort_places(selections, activity_ids, db, limit=limit)


def list_best_effort_history(
    selection: activity_streams_contracts.BestEffortSelection,
    db: Session,
    *,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
) -> list[activity_streams_contracts.ActivityBestEffort]:
    """Return one keyset slice of the counting efforts of a selection, newest activity first.

    Args:
        selection: The activities, scoped to what the caller may see, and the one kind read.
        db: Database session.
        after: The start and id of the last activity of the slice before, or ``None`` for the first slice.
        limit: Maximum number of efforts.

    Returns:
        The efforts, by the start of their activity and then its id, both descending.
    """
    return activity_streams_crud.list_best_effort_history(selection, db, after=after, limit=limit)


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


def retained_start_offsets(activity_ids: list[uuid.UUID], db: Session) -> dict[uuid.UUID, int]:
    """Return the first sample offset each trimmed activity actually keeps, in one batch.

    New trims store the normalized endpoints. An activity without samples or without a retained sample is absent, and
    its activity read keeps the stored bound rather than appearing at an instant no sample has.

    Args:
        activity_ids: IDs of the activities to resolve.
        db: Database session.

    Returns:
        The first retained offsets in milliseconds by activity ID.
    """
    windows = activity_integration.get_trim_windows(activity_ids, db)
    return activity_streams_crud.get_retained_start_offsets(windows, db)


def retained_trim_window(
    samples: activity_streams_contracts.ParsedSamples, *, keep_from_ms: int, keep_to_ms: int
) -> tuple[int, int] | None:
    """Return the endpoints a requested trim actually retains, on the recording's timeline.

    Args:
        samples: Every sample of the activity.
        keep_from_ms: The first requested offset to keep.
        keep_to_ms: The last requested offset to keep.

    Returns:
        The first and last retained offsets, or ``None`` when the request retains no sample.
    """
    return activity_streams_samples.retained_window(samples, keep_from_ms=keep_from_ms, keep_to_ms=keep_to_ms)


def rebuild_derived_samples(
    activity_id: uuid.UUID,
    samples: activity_streams_contracts.ParsedSamples,
    window: tuple[int, int] | None,
    db: Session,
) -> None:
    """Stage the route, heatmap and peaks of the stretch an activity keeps; the caller commits.

    The raw sample row and its timestamp stay unchanged. Every derived value is computed from the same retained samples,
    on their recording-relative timeline.

    Args:
        activity_id: The activity whose derived samples change.
        samples: Every sample of the activity.
        window: The first and last sample offset the activity keeps, in milliseconds from the recording's start;
            ``None`` when it keeps every sample.
        db: Database session.
    """
    kept = (
        samples
        if window is None
        else activity_streams_samples.retained_samples(samples, keep_from_ms=window[0], keep_to_ms=window[1])
    )
    activity_streams_crud.set_track_overview(
        activity_id,
        activity_streams_track_overview.overview_of(kept.latitude, kept.longitude) if kept is not None else "",
        activity_streams_crud.get_track_overview(activity_id, db),
        db,
    )
    activity_streams_crud.delete_heatmap_track(activity_id, db)
    if kept is not None:
        track = activity_streams_heatmap.build_track(kept.latitude, kept.longitude)
        if track is not None:
            activity_streams_crud.create_heatmap_track(activity_id, track, db)
    activity_streams_crud.delete_peaks(activity_id, db)
    if kept is not None:
        activity_streams_crud.create_peaks(activity_id, activity_streams_peaks.peaks_of(kept), db)


def get_all_samples(activity_id: uuid.UUID, db: Session) -> activity_streams_contracts.ParsedSamples | None:
    """Return every sample of an activity, whatever its trim window keeps.

    For a caller writing the window rather than reading through it: setting one needs the span of the whole recording to
    check the bounds against, and clearing one needs every sample back to re-derive the activity from them.

    Args:
        activity_id: The activity to read.
        db: Database session.

    Returns:
        The samples, or ``None`` when the activity has none.
    """
    return activity_streams_service.all_samples_of(activity_id, db)
