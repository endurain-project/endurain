"""Application-layer orchestration for activity streams.

Sits between the thin route and :mod:`crud`, matching the layering the activities core uses, and owns the access
decision so ``crud`` is left with nothing but persistence.

An activity's streams are one resource: its samples on one timeline, a list per channel. Each channel is gated by its
own parent flag (``hide_hr``, ``hide_power``, ``hide_cadence``, ...), so an activity can hide its heart rate while
still publishing its route; a hidden channel is ``null`` for a non-owner. ``hide_start_time`` strips nothing: the
offsets count from the start and show only the duration, which the activity shows anyway.

An activity outside its owner's detail window is served as one without samples, marked ``detail_locked``, to every
viewer alike.

The samples are read whole and masked, then optionally averaged into ``max_points`` buckets, so a client can ask for a
chart-sized series of a long activity. The zones and the aerobic decoupling always count every sample. A viewer other
than the owner gets the time in each zone without its bounds, as the bounds give the owner's thresholds away.
"""

import uuid
from collections.abc import Sequence
from datetime import date
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.pagination as core_pagination
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.crud as activity_streams_crud
import modules.activities.activity_streams.decoupling as activity_streams_decoupling
import modules.activities.activity_streams.heatmap as activity_streams_heatmap
import modules.activities.activity_streams.samples as activity_streams_samples
import modules.activities.activity_streams.schema as activity_streams_schema
import modules.activities.activity_streams.zones as activity_streams_zones
import modules.training.training_zones.contracts as training_zones_contracts
import modules.training.training_zones.integration_service as training_zones_integration
import modules.users.users.integration_service as users_integration

#: The parent ``hide_*`` flags that each withhold a served channel from a non-owner; any one set withholds it. A channel
#: no flag covers has none. A channel missing here is withheld, so a new channel stays owner-only until it is given a
#: rule. Speed and pace each answer to both flags because pace is the inverse of speed: the one left visible would give
#: the hidden one away. The distance answers to both too, as its change over the offsets is the speed.
_CHANNEL_HIDE_FLAGS: dict[str, tuple[str, ...]] = {
    "latitude": ("hide_map",),
    "longitude": ("hide_map",),
    "elevation": ("hide_elevation",),
    "heart_rate": ("hide_hr",),
    "power": ("hide_power",),
    "cadence": ("hide_cadence",),
    "speed": ("hide_speed", "hide_pace"),
    "pace": ("hide_speed", "hide_pace"),
    # Ambient temperature is none of the data a flag covers.
    "temperature": (),
    "distance": ("hide_speed", "hide_pace"),
}

#: Every channel the response carries: the stored ones, and pace derived from speed.
_SERVED_CHANNELS = (*activity_streams_constants.SAMPLE_CHANNELS, "pace")

#: The channels the aerobic decoupling is made from, by the output it compares the heart rate with. Any one hidden
#: withholds it.
_DECOUPLING_CHANNELS: dict[activity_streams_decoupling.DecouplingOutput, frozenset[str]] = {
    activity_streams_decoupling.DecouplingOutput.POWER: frozenset({"heart_rate", "power"}),
    activity_streams_decoupling.DecouplingOutput.SPEED: frozenset({"heart_rate", "speed", "elevation"}),
}


def _is_channel_hidden(activity: activity_schema.ActivityRead, channel: str) -> bool:
    """Return whether the activity hides a channel from other viewers.

    Args:
        activity: The parent activity.
        channel: The served channel name.

    Returns:
        True when any of the parent's hide flags for the channel is set, or when the channel has no rule.
    """
    if channel not in _CHANNEL_HIDE_FLAGS:
        return True
    return any(getattr(activity, flag) for flag in _CHANNEL_HIDE_FLAGS[channel])


def _local_day_of(activity: activity_schema.ActivityRead, user_id: uuid.UUID, db: Session) -> date:
    """Return the day an activity took place on, in the zone it was recorded in.

    A viewer may be given the activity without its start time or its zone, which the owner hid, but the zones are
    the owner's own and the same for every viewer, so when either is missing the day is read from the stored
    activity. One without a timezone is read in UTC, as the activity summaries read it; one without a start time
    takes the owner's today.

    Args:
        activity: The activity as the viewer reads it.
        user_id: The activity's owner.
        db: Database session.

    Returns:
        The activity's local date.
    """
    stored = activity
    if activity.start_time is None or activity.timezone is None:
        stored = activity_integration.get_activity(activity.id, db) or activity
    if stored.start_time is None:
        return users_integration.local_today(user_id, db)
    zone = ZoneInfo(stored.timezone or "UTC")
    return stored.start_time.astimezone(zone).date()


def _breakdown_of(
    scale: training_zones_contracts.ZoneScale,
    offsets_ms: Sequence[int],
    values: Sequence[float | None],
    *,
    zero_counts: bool,
    with_bounds: bool,
) -> activity_streams_schema.ZoneBreakdown | None:
    """Bin one channel's samples into the zones of a scale.

    Args:
        scale: The zones in force for the channel.
        offsets_ms: Each sample's time, in milliseconds from the activity start.
        values: Each sample's value, ``None`` where it has none.
        zero_counts: Whether a value of 0 is a measurement.
        with_bounds: Whether to give each zone's bounds. They let a reader work out the owner's thresholds, so only
            the owner gets them.

    Returns:
        The breakdown, or ``None`` when no zone holds any time.
    """
    times = activity_streams_zones.compute_zone_breakdown_sync(offsets_ms, values, scale.edges, zero_counts=zero_counts)
    if times is None:
        return None
    bounds = (None, *scale.edges, None) if with_bounds else (None,) * (len(scale.edges) + 2)
    return activity_streams_schema.ZoneBreakdown(
        method=scale.method,
        zones=[
            activity_streams_schema.ZoneTime(
                zone=number, low=bounds[number - 1], high=bounds[number], time_seconds=seconds, percent=percent
            )
            for number, (seconds, percent) in enumerate(zip(times.time_seconds, times.percent, strict=True), start=1)
        ],
    )


def _zones_of(
    samples: activity_streams_contracts.ParsedSamples,
    activity: activity_schema.ActivityRead,
    hidden: set[str],
    db: Session,
    *,
    is_owner: bool,
) -> dict[str, activity_streams_schema.ZoneBreakdown | None]:
    """Compute the heart-rate, power and pace zone breakdowns of an activity's samples.

    Zones are a function of the samples and the owner's zones and thresholds in force on the activity's day and
    sport, so they are computed per read rather than stored: a stored value would be stale the moment the owner
    changes a threshold or a set of zones. Pace zones bin the speed, so a zone's bounds ascend in metres per second.

    Args:
        samples: Every sample of the activity.
        activity: The parent activity, for its owner.
        hidden: The served channels the viewer may not read.
        db: Database session.
        is_owner: Whether the viewer owns the activity. Any other viewer gets the time in each zone but not its
            bounds, which would give the owner's thresholds away.

    Returns:
        A breakdown by response field, each ``None`` when the channel is absent or hidden, the activity has no owner,
        the zones cannot be worked out (an unknown threshold) or the channel holds no time.
    """
    # Each channel to bin: its response field, samples, hidden channel and whether a zero is a measurement.
    channels = (
        ("heart_rate_zones", samples.heart_rate, "heart_rate", False),
        ("power_zones", samples.power, "power", True),
        ("pace_zones", samples.speed, "pace", False),
    )
    wanted = [
        (field, values, zero)
        for field, values, channel, zero in channels
        if values is not None and channel not in hidden
    ]
    zones: dict[str, activity_streams_schema.ZoneBreakdown | None] = {field: None for field, *_ in channels}
    if not wanted or activity.user_id is None:
        return zones
    in_force = training_zones_integration.zones_in_force(
        activity.user_id,
        activity_constants.SPORT_BY_ACTIVITY_TYPE.get(activity.activity_type.stored),
        _local_day_of(activity, activity.user_id, db),
        db,
    )
    scales = {
        "heart_rate_zones": in_force.heart_rate,
        "power_zones": in_force.power,
        "pace_zones": in_force.pace,
    }
    for field, values, zero_counts in wanted:
        scale = scales[field]
        if scale is not None:
            zones[field] = _breakdown_of(
                scale, samples.offsets_ms, values, zero_counts=zero_counts, with_bounds=is_owner
            )
    return zones


def _decoupling_of(
    samples: activity_streams_contracts.ParsedSamples, activity: activity_schema.ActivityRead, hidden: set[str]
) -> float | None:
    """Return the aerobic decoupling of an activity's samples, in percent with two decimals.

    Args:
        samples: Every sample of the activity.
        activity: The parent activity, for its type.
        hidden: The served channels the viewer may not read.

    Returns:
        The percentage, or ``None`` when the activity has none or hides a channel it is made from.
    """
    stored_type = activity.activity_type.stored
    output = activity_streams_decoupling.output_of(
        samples, is_run=activity_constants.SPORT_BY_ACTIVITY_TYPE.get(stored_type) == "run"
    )
    if output is None or hidden & _DECOUPLING_CHANNELS[output]:
        return None
    percent = activity_streams_decoupling.decoupling_percent(
        samples, output, on_foot=activity_constants.is_step_cadence_type(stored_type)
    )
    return None if percent is None else round(percent, 2)


def all_samples_of(activity_id: uuid.UUID, db: Session) -> activity_streams_contracts.ParsedSamples | None:
    """Return every sample of an activity, whatever a trim window keeps or drops.

    Args:
        activity_id: The activity to read.
        db: Database session.

    Returns:
        The samples, or ``None`` when the activity has none.
    """
    return activity_streams_crud.get_activity_samples(activity_id, db)


def stored_samples_of(
    activity: activity_schema.ActivityRead, db: Session
) -> activity_streams_contracts.ParsedSamples | None:
    """Read an activity's samples, keeping only the stretch its trim window keeps.

    Args:
        activity: The parent activity, whose trim window narrows what is read.
        db: Database session.

    Returns:
        The samples, or ``None`` when the activity has none or its window keeps nothing.
    """
    samples = all_samples_of(activity.id, db)
    return None if samples is None else _trimmed_window_of(activity, samples)


def _trimmed_window_of(
    activity: activity_schema.ActivityRead, samples: activity_streams_contracts.ParsedSamples
) -> activity_streams_contracts.ParsedSamples | None:
    """Return the samples an activity's trim window keeps.

    The window is stored on the activity rather than cut out of the samples, so clearing it brings every sample back
    and the stored series stays what the activity's file holds.

    Args:
        activity: The activity, whose bounds are both set when it is trimmed.
        samples: Every sample of the activity.

    Returns:
        The samples themselves when the activity is not trimmed, else the kept stretch, or ``None`` when the window
        keeps nothing.
    """
    if activity.trim_start_ms is None or activity.trim_end_ms is None:
        return samples
    return activity_streams_samples.trim_samples(
        samples, keep_from_ms=activity.trim_start_ms, keep_to_ms=activity.trim_end_ms
    )


def _serve(
    activity: activity_schema.ActivityRead,
    *,
    is_owner: bool,
    max_points: int | None,
    db: Session,
) -> activity_streams_schema.ActivitySamplesRead:
    """Build the streams of an activity as one viewer reads them.

    Args:
        activity: The parent activity, already readable by the viewer.
        is_owner: Whether the viewer owns the activity and so sees every channel.
        max_points: The most samples to return, or ``None`` for every sample.
        db: Database session.

    Returns:
        The streams: an empty timeline with every channel ``null`` when the activity has no samples or its detail is
        locked.
    """
    detail_locked = activity_integration.get_locked_detail_days(activity.id, db) is not None
    hidden = set() if is_owner else {channel for channel in _SERVED_CHANNELS if _is_channel_hidden(activity, channel)}
    samples = (
        activity_streams_contracts.ParsedSamples(offsets_ms=[])
        if detail_locked
        else stored_samples_of(activity, db) or activity_streams_contracts.ParsedSamples(offsets_ms=[])
    )
    zones = _zones_of(samples, activity, hidden, db, is_owner=is_owner)
    served = activity_streams_samples.downsample(samples, max_points) if max_points else samples

    channels: dict[str, list[float | None] | None] = {
        name: getattr(served, name) for name in activity_streams_constants.SAMPLE_CHANNELS
    }
    channels["pace"] = None if served.speed is None else activity_streams_samples.pace_from_speed(served.speed)
    return activity_streams_schema.ActivitySamplesRead(
        detail_locked=detail_locked,
        offsets_ms=served.offsets_ms,
        heart_rate_zones=zones["heart_rate_zones"],
        power_zones=zones["power_zones"],
        pace_zones=zones["pace_zones"],
        decoupling_percent=_decoupling_of(samples, activity, hidden),
        **{name: None if name in hidden else values for name, values in channels.items()},
    )


def get_activity_streams(
    activity_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    max_points: int | None = None,
) -> activity_streams_schema.ActivitySamplesRead:
    """Return an activity's streams for an authenticated caller, masked per channel.

    Args:
        activity_id: The parent activity.
        requester_user_id: The authenticated caller.
        db: Database session.
        max_points: The most samples to return, or ``None`` for every sample.

    Returns:
        The streams.

    Raises:
        NotFoundError: When the activity does not exist or is not visible to the caller, indistinguishable on purpose
            so the endpoint cannot be used to probe which activities exist.
    """
    activity = activity_integration.resolve_readable_parent(activity_id, requester_user_id, db)
    if activity is None:
        raise core_exceptions.NotFoundError("Activity not found")
    return _serve(activity, is_owner=requester_user_id == activity.user_id, max_points=max_points, db=db)


def get_public_activity_streams(
    activity_id: uuid.UUID,
    db: Session,
    *,
    max_points: int | None = None,
) -> activity_streams_schema.ActivitySamplesRead:
    """Return a publicly shared activity's streams, masked per channel.

    Args:
        activity_id: The parent activity.
        db: Database session.
        max_points: The most samples to return, or ``None`` for every sample.

    Returns:
        The streams.

    Raises:
        NotFoundError: When the activity is not publicly shareable, indistinguishable on purpose since this endpoint
            is unauthenticated.
    """
    activity = activity_integration.resolve_public_parent(activity_id, db)
    if activity is None:
        raise core_exceptions.NotFoundError("Activity not found")
    return _serve(activity, is_owner=False, max_points=max_points, db=db)


def get_heatmap(
    user_id: uuid.UUID,
    viewport: activity_streams_contracts.HeatmapViewport,
    db: Session,
    *,
    scope: activity_constants.HeatmapScope,
    activity_types: Sequence[activity_constants.ActivityType] | None,
    start_date: date | None,
    end_date: date | None,
) -> activity_streams_schema.HeatmapRead:
    """Aggregate the activity routes a user may see into the heatmap cells of one map viewport.

    A cell counts the activities whose route passes through it. The cells are those of the viewport's zoom, aligned with
    its map tiles, up to ``HEATMAP_MAX_GRID_ZOOM``, whose cells also answer a higher zoom.

    Args:
        user_id: The authenticated caller.
        viewport: The map viewport.
        db: Database session.
        scope: Whose activities count: the caller's own, or also the ones of others whose map the caller may see.
        activity_types: Optional activity types filter.
        start_date: Optional inclusive start date filter.
        end_date: Optional inclusive end date filter.

    Returns:
        The cells of the viewport and the extent of every matching route.
    """
    activity_ids = activity_integration.select_heatmap_activity_ids(
        user_id, db, scope=scope, activity_types=activity_types, start_date=start_date, end_date=end_date
    )
    zoom = activity_streams_heatmap.grid_zoom(viewport.zoom)
    # The cells the viewport's edges cut are counted whole.
    min_x, max_y = activity_streams_heatmap.cell_at(viewport.south, viewport.west, zoom)
    max_x, min_y = activity_streams_heatmap.cell_at(viewport.north, viewport.east, zoom)
    counts = activity_streams_crud.aggregate_heatmap_cells(
        activity_ids, zoom=zoom, min_x=min_x, max_x=max_x, min_y=min_y, max_y=max_y, db=db
    )
    cells = []
    for count in counts:
        latitude, longitude = activity_streams_heatmap.cell_centre(count.cell_x, count.cell_y, zoom)
        cells.append(activity_streams_schema.HeatmapCell(latitude=latitude, longitude=longitude, count=count.count))
    extent = activity_streams_crud.get_heatmap_extent(activity_ids, db)
    bounds = None
    if extent is not None:
        extent_min_x, extent_max_x, extent_min_y, extent_max_y = extent
        extent_zoom = activity_streams_constants.HEATMAP_MAX_GRID_ZOOM
        north, west = activity_streams_heatmap.cell_corner(extent_min_x, extent_min_y, extent_zoom)
        south, east = activity_streams_heatmap.cell_corner(extent_max_x + 1, extent_max_y + 1, extent_zoom)
        bounds = activity_streams_schema.HeatmapBounds(south=south, west=west, north=north, east=east)
    return activity_streams_schema.HeatmapRead(
        zoom=viewport.zoom,
        cell_size_px=activity_streams_heatmap.cell_size_px(viewport.zoom),
        max_count=max((cell.count for cell in cells), default=0),
        bounds=bounds,
        cells=cells,
    )


def list_track_overviews(
    user_id: uuid.UUID,
    db: Session,
    *,
    cursor: str | None,
    num_records: int,
) -> activity_streams_schema.TrackOverviewPage:
    """Return one keyset slice of the caller's own simplified tracks, newest first, for the global map.

    The owner reads their own activities, so no visibility mask applies and the ones they hide are drawn. Virtual
    activities have no track on the map, and neither has an activity without GPS samples: a multisport activity is
    drawn by the tracks of its legs, each in its own sport. A multisport activity lists every leg, a leg without GPS
    too, so each counts in its sport as the summary counts it. A slice covers ``num_records`` activities, a multisport
    activity with its legs counting as one, and one without a track has no item, so a slice can hold fewer items than
    that, even none, and still name a next one. An activity older than the days the account sees in detail keeps its
    item, without a track on it or on any leg.

    Args:
        user_id: The caller, whose activities are read.
        db: Database session.
        cursor: Opaque cursor from the previous slice, or ``None`` to start.
        num_records: Slice size, in activities.

    Returns:
        The slice of tracks and the cursor for the next one.

    Raises:
        InvalidInputError: When the cursor is not one this server issued.
    """
    after = core_pagination.decode_uuid_cursor(cursor) if cursor else None
    # Over-fetch by one: the extra reference proves another slice exists without a second query, and its track is
    # not looked up.
    refs = activity_integration.list_track_refs_after(user_id, after, num_records + 1, db)
    has_more = len(refs) > num_records
    refs = refs[:num_records]
    detail_days = activity_integration.get_detail_days(user_id, db)
    locked = {ref.id for ref in refs if activity_integration.is_outside_detail_window(ref.start_time, detail_days)}
    served_ids: list[uuid.UUID] = []
    locked_ids: list[uuid.UUID] = []
    for ref in refs:
        (locked_ids if ref.id in locked else served_ids).extend((ref.id, *(leg.id for leg in ref.legs)))
    tracks = {
        overview.activity_id: overview.track for overview in activity_streams_crud.get_track_overviews(served_ids, db)
    }
    drawable = tracks.keys() | set(activity_streams_crud.list_ids_with_track_overview(locked_ids, db))
    items = [
        activity_streams_schema.TrackOverviewRead(
            activity_id=ref.id,
            activity_type=activity_constants.ActivityType.from_stored(ref.activity_type),
            name=ref.name,
            distance=ref.distance,
            total_timer_time=ref.total_timer_time,
            started_at=ref.start_time,
            ended_at=ref.end_time,
            start_date=ref.start_date,
            end_date=ref.end_date,
            track=tracks.get(ref.id),
            detail_locked=ref.id in locked,
            legs=[
                activity_streams_schema.TrackOverviewLeg(
                    activity_type=activity_constants.ActivityType.from_stored(leg.activity_type),
                    track=tracks.get(leg.id),
                )
                for leg in ref.legs
            ],
        )
        for ref in refs
        if ref.id in drawable or any(leg.id in drawable for leg in ref.legs)
    ]
    next_cursor = core_pagination.encode_cursor(refs[-1].start_time, refs[-1].id) if has_more else None
    return activity_streams_schema.TrackOverviewPage(
        items=items, num_records=num_records, next_cursor=next_cursor, detail_days=detail_days
    )
