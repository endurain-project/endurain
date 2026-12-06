"""Utilities for parsing GPX files into activity data."""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from math import isfinite
from pathlib import Path

import gpxpy
import gpxpy.gpx

import core.exceptions as core_exceptions
import core.logger as core_logger
import core.sanitization as core_sanitization
import core.timezone as core_timezone
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_file_import.parser_utils as activity_file_import_parser_utils
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.computation as activities_computation

logger = core_logger.get_logger(__name__)

# Inclusive plausible elevation range in meters. Values outside this range
# (or non-finite) are dropped to guard against sentinel/garbage readings.
_ELEVATION_MIN = -9999.99
_ELEVATION_MAX = 9999.99


@dataclass
class ParseState:
    """Mutable state accumulated while parsing a GPX file.

    Attributes are grouped into activity metadata, aggregate metrics,
    waypoint streams, segment-local cursors, and stream-presence flags.
    """

    timezone: str
    activity_name: str = activity_constants.DEFAULT_ACTIVITY_NAME
    activity_type: str | int = "Workout"
    activity_description: str | None = None
    calories: int | None = None
    distance: float = 0.0
    avg_hr: float | None = None
    max_hr: float | None = None
    avg_cadence: float | None = None
    max_cadence: float | None = None
    avg_power: float | None = None
    max_power: float | None = None
    normalized_power: float | None = None
    avg_speed: float | None = None
    max_speed: float | None = None
    ele_gain: float | None = None
    ele_loss: float | None = None
    pace: float = 0
    moving_time: float = 0.0
    pause_threshold: float = activity_file_import_parser_utils.PAUSE_DETECTION_THRESHOLD_SECONDS
    first_waypoint_time: datetime | None = None
    last_waypoint_time: datetime | None = None
    gear_id: uuid.UUID | None = None
    city: str | None = None
    town: str | None = None
    country: str | None = None
    lat_lon_waypoints: list[activity_streams_contracts.LatLonWaypoint] = field(default_factory=list)
    ele_waypoints: list[activity_streams_contracts.ElevationWaypoint] = field(default_factory=list)
    hr_waypoints: list[activity_streams_contracts.HeartRateWaypoint] = field(default_factory=list)
    cad_waypoints: list[activity_streams_contracts.CadenceWaypoint] = field(default_factory=list)
    power_waypoints: list[activity_streams_contracts.PowerWaypoint] = field(default_factory=list)
    vel_waypoints: list[activity_streams_contracts.VelocityWaypoint] = field(default_factory=list)
    measured_vel_indices: set[int] = field(default_factory=set)
    pace_waypoints: list[activity_streams_contracts.PaceWaypoint] = field(default_factory=list)
    prev_latitude: float | None = None
    prev_longitude: float | None = None
    prev_waypoint_time: datetime | None = None
    lat_lon_segments: list[list[activity_streams_contracts.LatLonWaypoint]] = field(default_factory=list)
    segment_start_idx: int = 0
    is_lat_lon_set: bool = False
    is_elevation_set: bool = False
    is_power_set: bool = False
    is_heart_rate_set: bool = False
    is_cadence_set: bool = False
    is_velocity_set: bool = False

    def reset_segment(self) -> None:
        """Clear cursors that must not carry across GPX segments."""
        self.prev_latitude = None
        self.prev_longitude = None
        self.prev_waypoint_time = None

    def close_segment(self) -> None:
        """Flush waypoints accumulated since the last segment boundary.

        Appends the open sub-segment to ``lat_lon_segments`` when it holds
        at least two points (shorter runs carry no distance or laps), then
        advances the segment cursor. Called at ``<trkseg>`` ends and at
        detected pause boundaries (issue #571).
        """
        segment_waypoints = self.lat_lon_waypoints[self.segment_start_idx :]
        if len(segment_waypoints) >= 2:
            self.lat_lon_segments.append(segment_waypoints)
        self.segment_start_idx = len(self.lat_lon_waypoints)

    def effective_timer_time(self) -> float:
        """Return moving time, falling back to wall-clock elapsed time.

        The fallback keeps summary-only or fully-paused tracks from
        reporting a zero timer time.
        """
        if self.moving_time > 0:
            return self.moving_time
        if self.first_waypoint_time is None or self.last_waypoint_time is None:
            return 0.0
        return (self.last_waypoint_time - self.first_waypoint_time).total_seconds()


def _extension_local_name(tag: str) -> str:
    """Return a lowercase XML local name from a namespaced tag.

    Args:
        tag: ElementTree tag in plain, prefixed, or Clark notation.

    Returns:
        Lowercase local tag name.
    """
    return tag.rsplit("}", maxsplit=1)[-1].rsplit(":", maxsplit=1)[-1].lower()


def _safe_optional_int(text: str | None) -> int | None:
    """Convert extension text to an integer if possible.

    Args:
        text: Raw extension text.

    Returns:
        Parsed integer, or None when the text is empty or invalid.
    """
    if text is None:
        return None

    try:
        return int(float(text.strip()))
    except ValueError:
        return None


def _safe_int(text: str | None) -> int:
    """Convert extension text to an integer if possible.

    Args:
        text: Raw extension text.

    Returns:
        Parsed integer, or 0 when the text is empty or invalid.
    """
    value = _safe_optional_int(text)
    return value if value is not None else 0


def _sanitize_elevation(elevation: float | None) -> float | None:
    """Return elevation only when it is finite and plausible.

    Args:
        elevation: Raw elevation value from a GPX trackpoint.

    Returns:
        Elevation in meters, or None when missing or invalid.
    """
    if elevation is None or not isfinite(elevation):
        return None

    if _ELEVATION_MIN <= elevation <= _ELEVATION_MAX:
        return elevation

    return None


def _extract_extension_data(
    point: gpxpy.gpx.GPXTrackPoint,
) -> tuple[int | None, int | None, int | None]:
    """Extract HR, cadence, and power from extensions.

    Args:
        point: A gpxpy trackpoint with optional extension elements.

    Returns:
        Tuple of sensor values, with None for absent tags.
    """
    heart_rate: int | None = None
    cadence: int | None = None
    power: int | None = None

    if not point.extensions:
        return heart_rate, cadence, power

    for extension in point.extensions:
        for element in extension.iter():
            tag = _extension_local_name(element.tag)
            value = _safe_int(element.text)

            if tag in ("hr", "heartrate", "heart_rate"):
                heart_rate = value
            elif tag in ("cad", "cadence"):
                cadence = value
            elif tag in ("power", "PowerInWatts"):
                power = value

    return heart_rate, cadence, power


def _extract_track_calories(
    track: gpxpy.gpx.GPXTrack,
) -> int | None:
    """Extract total calories from track-level extensions.

    Sums every ``Calories`` element found beneath the track's extension
    blocks so files with multiple extension containers aggregate correctly.

    Args:
        track: GPX track with optional extension elements.

    Returns:
        Calories as an integer, or None when absent or invalid.
    """
    if not track.extensions:
        return None

    total: int | None = None
    for extension in track.extensions:
        for element in extension.iter():
            if _extension_local_name(element.tag) != "calories":
                continue
            value = _safe_optional_int(element.text)
            if value is None:
                continue
            total = (total or 0) + value

    return total


def _init_parsing_state(
    activity_name_input: str | None,
    timezone: str,
) -> ParseState:
    """Initialize mutable state for a GPX parse run.

    Args:
        activity_name_input: Optional user-supplied name.
        timezone: Default timezone string.

    Returns:
        ParseState with all tracking fields at default values.
    """
    return ParseState(
        timezone=timezone,
        activity_name=activity_name_input or activity_constants.DEFAULT_ACTIVITY_NAME,
    )


def _process_track_metadata(
    track: gpxpy.gpx.GPXTrack,
    gpx: gpxpy.gpx.GPX,
    state: ParseState,
) -> None:
    """Extract track-level metadata into parsing state.

    Args:
        track: GPX track object.
        gpx: Root GPX object.
        state: Mutable parse state.
    """
    state.activity_name = track.name or gpx.name or activity_constants.DEFAULT_ACTIVITY_NAME
    # Sanitized here, as storage would, so a long file description (such as a generated stats table) is cleaned
    # and cut to the contract's length limit instead of failing the whole import. One left empty is no description.
    state.activity_description = core_sanitization.sanitize_markdown(track.description or gpx.description) or None
    state.activity_type = track.type or "Workout"

    calories = _extract_track_calories(track)
    if calories is not None:
        state.calories = (state.calories or 0) + calories


def _process_trackpoint(
    point: gpxpy.gpx.GPXTrackPoint,
    state: ParseState,
) -> None:
    """Process a single trackpoint and update parsing state.

    Args:
        point: GPX trackpoint to process.
        state: Mutable parse state.
    """
    latitude = point.latitude
    longitude = point.longitude
    elevation = _sanitize_elevation(point.elevation)
    time = point.time

    # Skip trackpoints without time (OsmAnd exports)
    if time is None:
        return

    if state.prev_waypoint_time is not None:
        delta = (time - state.prev_waypoint_time).total_seconds()
        if delta > state.pause_threshold:
            # Recording pause (issue #571): split the segment so the gap
            # contributes neither distance nor speed, and keep the gap out
            # of the moving time.
            state.close_segment()
            state.reset_segment()
        elif delta > 0:
            state.moving_time += delta
        # Non-positive deltas (duplicate/out-of-order timestamps) add nothing
        # and leave the previous point as the baseline below.

    if elevation is not None:
        state.is_elevation_set = True

    if state.first_waypoint_time is None:
        state.first_waypoint_time = time

    heart_rate, cadence, raw_power = _extract_extension_data(point)
    power: int | None = raw_power

    if heart_rate is not None and heart_rate != 0:
        state.is_heart_rate_set = True
    if cadence is not None and cadence != 0:
        state.is_cadence_set = True
    if raw_power is not None and raw_power != 0:
        state.is_power_set = True
    else:
        power = None

    instant_speed = activities_computation.calculate_instant_speed(
        state.prev_waypoint_time,
        time,
        latitude,
        longitude,
        state.prev_latitude,
        state.prev_longitude,
    )

    instant_pace: float = 0
    if instant_speed > 0:
        instant_pace = 1 / instant_speed
        state.is_velocity_set = True

    timestamp = core_timezone.format_utc(time)

    # A segment's first point (and a non-advancing clock) yields a 0 placeholder, not a
    # measurement; lap and max speed skip it by stream index, the stored stream keeps it.
    if (
        state.prev_waypoint_time is not None
        and state.prev_latitude is not None
        and state.prev_longitude is not None
        and time > state.prev_waypoint_time
    ):
        state.measured_vel_indices.add(len(state.vel_waypoints))

    if latitude is not None and longitude is not None:
        state.lat_lon_waypoints.append(
            {
                "time": timestamp,
                "lat": latitude,
                "lon": longitude,
            }
        )
        state.is_lat_lon_set = True

    if elevation is not None:
        state.ele_waypoints.append({"time": timestamp, "ele": elevation})
    if heart_rate is not None:
        state.hr_waypoints.append({"time": timestamp, "hr": heart_rate})
    if cadence is not None:
        state.cad_waypoints.append({"time": timestamp, "cad": cadence})
    if power is not None:
        state.power_waypoints.append({"time": timestamp, "power": power})
    state.vel_waypoints.append({"time": timestamp, "vel": instant_speed})
    state.pace_waypoints.append({"time": timestamp, "pace": instant_pace})

    if state.prev_waypoint_time is None or time > state.prev_waypoint_time:
        state.prev_latitude = latitude
        state.prev_longitude = longitude
        state.prev_waypoint_time = time
    state.last_waypoint_time = time


def _compute_derived_metrics(
    state: ParseState,
) -> None:
    """Compute derived activity metrics and update state.

    Args:
        state: Mutable parse state.
    """
    if state.ele_waypoints:
        gain, loss = activities_computation.compute_elevation_gain_and_loss(
            elevations=state.ele_waypoints,
        )
        state.ele_gain = gain
        state.ele_loss = loss

    state.pace = activities_computation.calculate_pace_from_duration(
        state.distance,
        state.effective_timer_time(),
    )

    state.activity_type = activity_constants.define_activity_type(
        str(state.activity_type),
    )

    if state.hr_waypoints:
        state.avg_hr, state.max_hr = activities_computation.calculate_avg_and_max(
            state.hr_waypoints,
            "hr",
        )

    if state.cad_waypoints:
        state.avg_cadence, state.max_cadence = activities_computation.calculate_avg_and_max(
            state.cad_waypoints,
            "cad",
        )

        # GPX cadence extensions (Garmin TrackPointExtension ``cad``) carry
        # no unit marker and report running cadence as a single-leg rate (rpm),
        # so running types are converted to steps per minute (spm). GPX has no
        # fractional cadence.
        if activity_constants.is_running_cadence_type(state.activity_type):
            state.avg_cadence = activities_computation.double_running_cadence(state.avg_cadence)
            state.max_cadence = activities_computation.double_running_cadence(state.max_cadence)
            state.cad_waypoints = activities_computation.double_cadence_waypoints(state.cad_waypoints)

    if state.vel_waypoints:
        state.avg_speed, state.max_speed = activities_computation.calculate_avg_and_max(
            state.vel_waypoints,
            "vel",
        )
        state.max_speed = activities_computation.calculate_robust_max(
            [
                waypoint["vel"]
                for waypoint in activity_file_import_parser_utils.measured_speed_samples(
                    state.vel_waypoints, state.measured_vel_indices
                )
            ],
        )

    if state.power_waypoints:
        (
            state.avg_power,
            state.max_power,
            state.normalized_power,
        ) = activity_file_import_parser_utils.calculate_power_metrics(state.power_waypoints)

    if state.activity_type not in activity_constants.VIRTUAL_ACTIVITY_TYPES and state.is_lat_lon_set:
        state.timezone = activity_file_import_parser_utils.resolve_timezone_from_lat_lon(
            state.lat_lon_waypoints[0]["lat"],
            state.lat_lon_waypoints[0]["lon"],
            state.timezone,
        )


def _build_activity_schema(
    state: ParseState,
    user_id: uuid.UUID,
) -> activity_contracts.ActivityCore:
    """Build an ActivityCore ingestion contract from parsed state.

    Domain fields (privacy, gear, provider ids) are intentionally left unset —
    the ``activity_ingestion`` enrichment seam populates them after parsing so
    the parser stays pure.

    Args:
        state: Parsed GPX state.
        user_id: ID of the user.

    Returns:
        Populated Activity schema instance.
    """
    if state.first_waypoint_time is None or state.last_waypoint_time is None:
        raise core_exceptions.ProcessingError("Missing waypoint timestamps in GPX parse state")
    elapsed = (state.last_waypoint_time - state.first_waypoint_time).total_seconds()
    return activity_contracts.ActivityCore(
        user_id=user_id,
        name=state.activity_name,
        description=state.activity_description,
        distance=round(state.distance) if state.distance else 0,
        activity_type=activity_constants.ActivityType.from_stored(int(state.activity_type)),
        start_time=core_timezone.to_utc_second(state.first_waypoint_time),
        end_time=core_timezone.to_utc_second(state.last_waypoint_time),
        timezone=state.timezone,
        total_elapsed_time=elapsed,
        total_timer_time=state.effective_timer_time(),
        city=state.city,
        town=state.town,
        country=state.country,
        # A flat activity has a genuine 0 m gain/loss, distinct from missing data.
        elevation_gain=(round(state.ele_gain) if state.ele_gain is not None else None),
        elevation_loss=(round(state.ele_loss) if state.ele_loss is not None else None),
        pace=state.pace,
        average_speed=state.avg_speed,
        max_speed=state.max_speed,
        average_power=(round(state.avg_power) if state.avg_power else None),
        max_power=round(state.max_power) if state.max_power else None,
        normalized_power=(round(state.normalized_power) if state.normalized_power else None),
        average_hr=round(state.avg_hr) if state.avg_hr else None,
        max_hr=round(state.max_hr) if state.max_hr else None,
        average_cad=(round(state.avg_cadence) if state.avg_cadence else None),
        max_cad=(round(state.max_cadence) if state.max_cadence else None),
        calories=state.calories,
        strava_gear_id=None,
        strava_activity_id=None,
        garminconnect_activity_id=None,
        garminconnect_gear_id=None,
    )


def parse_gpx_file(
    file: str,
    user_id: uuid.UUID,
    *,
    activity_name_input: str | None = None,
    default_timezone: str,
    distance_per_lap_km: float = activity_file_import_parser_utils.DEFAULT_LAP_DISTANCE_KM,
) -> activity_file_import_parser_utils.ActivityFilePayload[activity_file_import_parser_utils.LapMetrics]:
    """Parse a GPX file into structured activity data.

    Args:
        file: Path to the GPX file on disk.
        user_id: ID of the user uploading the file.
        activity_name_input: Optional override for the activity name.
        default_timezone: The owner's IANA timezone, used only when the file yields
            none of its own.
        distance_per_lap_km: Distance in km after which an automatic lap closes (a GPX file carries no device laps).

    Returns:
        The payload with the ActivityCore contract, waypoint arrays, lap data, and boolean stream flags; it
        carries no temperature stream, which GPX does not record.

    Raises:
        InvalidInputError: If the content is not valid GPX, or has no tracks, no segments, or no valid
            timed trackpoints, or the parser fails on it in any other way.
        ProcessingError: If the file cannot be read.
    """
    try:
        logger.debug("GPX parse start", extra=core_logger.context(file=Path(file).name, user_id=user_id))
        state = _init_parsing_state(
            activity_name_input,
            # A GPX track normally yields a timezone from its first GPS point;
            # this only applies when it has none (a track-less/indoor export).
            default_timezone,
        )

        with Path(file).open("r", encoding="utf-8") as gpx_file:
            gpx = gpxpy.parse(gpx_file)

            if not gpx.tracks:
                raise core_exceptions.InvalidInputError("Invalid GPX file - no tracks found in the GPX file")

            state.pause_threshold = activity_file_import_parser_utils.pause_threshold_seconds(
                [
                    point.time
                    for track in gpx.tracks
                    for segment in track.segments
                    for point in segment.points
                    if point.time is not None
                ]
            )

            for track in gpx.tracks:
                _process_track_metadata(track, gpx, state)

                if not track.segments:
                    raise core_exceptions.InvalidInputError("Invalid GPX file - no segments found in the GPX file")

                for segment in track.segments:
                    state.reset_segment()

                    for point in segment.points:
                        _process_trackpoint(point, state)

                    state.close_segment()

        if state.first_waypoint_time is None or state.last_waypoint_time is None:
            raise core_exceptions.InvalidInputError("Invalid GPX file - no trackpoints with valid time data found")

        if not state.lat_lon_segments and len(state.lat_lon_waypoints) < 2:
            raise core_exceptions.InvalidInputError(
                "Invalid GPX file - no valid segments with at least two timed GPS trackpoints found"
            )

        # Sum distance per segment (not across the full flat waypoint list) so
        # that gaps between segments are never counted as travelled distance.
        state.distance = sum(
            activity_file_import_parser_utils.compute_distance_from_waypoints(segment_waypoints)
            for segment_waypoints in state.lat_lon_segments
        )

        _compute_derived_metrics(state)

        activity = _build_activity_schema(state, user_id)

        smoothed_ele_waypoints = activities_computation.smooth_elevation_stream(state.ele_waypoints)
        laps: list[activity_file_import_parser_utils.LapMetrics] = []
        for segment_waypoints in state.lat_lon_segments:
            laps.extend(
                activity_file_import_parser_utils.generate_activity_laps(
                    segment_waypoints,
                    state.ele_waypoints,
                    state.power_waypoints,
                    state.hr_waypoints,
                    state.cad_waypoints,
                    state.vel_waypoints,
                    distance_per_lap_km=distance_per_lap_km,
                    measured_vel_indices=state.measured_vel_indices,
                    smoothed_ele_waypoints=smoothed_ele_waypoints,
                )
            )

        logger.debug(
            "GPX parse complete",
            extra=core_logger.context(
                user_id=user_id,
                activity_type=activity.activity_type,
                distance_m=activity.distance,
                segments=len(state.lat_lon_segments),
                laps=len(laps),
                gps_points=len(state.lat_lon_waypoints),
                has_hr=bool(state.hr_waypoints),
                has_power=bool(state.power_waypoints),
                has_cadence=bool(state.cad_waypoints),
                has_elevation=bool(state.ele_waypoints),
                has_velocity=bool(state.vel_waypoints),
            ),
        )

        return {
            "activity": activity,
            "is_elevation_set": bool(state.ele_waypoints),
            "ele_waypoints": state.ele_waypoints,
            "is_power_set": bool(state.power_waypoints),
            "power_waypoints": state.power_waypoints,
            "is_heart_rate_set": state.is_heart_rate_set,
            "hr_waypoints": state.hr_waypoints,
            "is_velocity_set": bool(state.vel_waypoints),
            "vel_waypoints": state.vel_waypoints,
            "pace_waypoints": state.pace_waypoints,
            "is_cadence_set": state.is_cadence_set,
            "cad_waypoints": state.cad_waypoints,
            "is_lat_lon_set": bool(state.lat_lon_waypoints),
            "lat_lon_waypoints": state.lat_lon_waypoints,
            "laps": laps,
        }

    except core_exceptions.DomainError:
        raise
    except (gpxpy.gpx.GPXException, ValueError) as err:
        # The uploader's file is the problem (broken XML, undecodable bytes), so a retry reaches the same verdict.
        logger.debug("Rejected a malformed GPX file", exc_info=err, extra=core_logger.context(user_id=user_id))
        raise core_exceptions.InvalidInputError("Failed to parse GPX file") from err
    except OSError as err:
        logger.debug("Error in parse_gpx_file", exc_info=err, extra=core_logger.context(user_id=user_id))
        raise core_exceptions.ProcessingError("Failed to read GPX file") from err
    except Exception as err:
        # Any other failure on these bytes recurs on every retry, so the file is refused rather than retried;
        # the traceback is kept at WARNING in case the parser itself is at fault.
        # The exception text can carry file paths / parser internals, so it is logged but never returned (OWASP A09).
        logger.warning("Could not parse a GPX file", exc_info=err, extra=core_logger.context(user_id=user_id))
        raise core_exceptions.InvalidInputError("Can't parse GPX file") from err
