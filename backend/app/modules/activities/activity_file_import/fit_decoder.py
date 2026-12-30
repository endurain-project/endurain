"""The FIT decoder: one FIT file in, one :class:`recording.Recording` out, with no math.

Records become one time-ordered sample table for the file. Each session message becomes a session whose records
run from its start through its own end (start plus elapsed time, inclusive), cut short, exclusive, at the next
session's start; a session with no elapsed time runs to the next start, the last one to the end of the file. Records
written after a session's own end belong to no session. Laps, lengths, sets and climbs go to the session whose start
is the latest one at or before their time. Messages with no time of their own (split summaries, timeless sets and
lengths) belong to the session message that follows them in the file, or to the last session when none follows. The
frame-level readers the decoder needs sit at the top of the module.
"""

import bisect
import io
import math
import struct
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cache
from types import MappingProxyType
from typing import Any, BinaryIO, TypedDict, TypeGuard

import fitdecode

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_climbs.constants as activity_climbs_constants
import modules.activities.activity_climbs.contracts as activity_climbs_contracts
import modules.activities.activity_file_import.recording as activity_file_import_recording
import modules.activities.activity_workout_steps.contracts as activity_workout_steps_contracts

#: A FIT enum field decodes to its profile name, or to the raw number when the profile has no name for it.
type FitEnum = str | int


class FitFileId(TypedDict, total=False):
    """A FIT file-id message's fields; all present once the message is read, none for a file without one.

    Attributes:
        type: The file type.
        manufacturer: The device manufacturer.
        product: The device product.
        serial_number: The device serial number.
        time_created: When the file was created.
    """

    type: FitEnum | None
    manufacturer: FitEnum | None
    product: FitEnum | None
    serial_number: int | None
    time_created: datetime | None


@dataclass(frozen=True, slots=True)
class FitExerciseCatalogue:
    """The FIT profile's exercise labels as canonical keys, read from the profile ``fitdecode`` ships.

    Attributes:
        categories: Category code to category key (``0`` -> ``bench_press``).
        exercises: Category code to a mapping of exercise name code to exercise key (``1`` ->
            ``barbell_bench_press`` under category ``0``).
    """

    categories: Mapping[int, str]
    exercises: Mapping[int, Mapping[int, str]]

    def category_key(self, code: int) -> str | None:
        """Look up a category's canonical key.

        Args:
            code: The ``exercise_category`` code.

        Returns:
            The key, or ``None`` when the profile has no such category.
        """
        return self.categories.get(code)

    def exercise_key(self, category: int, code: int) -> str | None:
        """Look up an exercise's canonical key within its category.

        Args:
            category: The ``exercise_category`` code.
            code: The ``exercise_name`` code, whose meaning depends on the category.

        Returns:
            The key, or ``None`` when the category or the name code is unknown.
        """
        return self.exercises.get(category, {}).get(code)


@cache
def get_exercise_catalogue() -> FitExerciseCatalogue:
    """Read the exercise catalogue from the FIT profile ``fitdecode`` ships.

    The profile is static data, so it is read once per process. Each category's names sit in the profile's
    ``<category key>_exercise_name`` enum; a category without such an enum has no names.

    Returns:
        The immutable catalogue.
    """
    types = fitdecode.profile.FIELD_TYPES
    categories: dict[int, str] = dict(types["exercise_category"].enum or {})
    exercises = {
        code: MappingProxyType(dict(types[f"{key}_exercise_name"].enum or {}))
        for code, key in categories.items()
        if f"{key}_exercise_name" in types
    }
    return FitExerciseCatalogue(MappingProxyType(categories), MappingProxyType(exercises))


def parse_frame_set(frame: fitdecode.FitDataMessage) -> list[object]:
    """Extract the set fields from a FIT set frame.

    Args:
        frame: The decoded FIT data message.

    Returns:
        The set values as a list, in the parser's field order.
    """
    keys_value = [
        "duration",
        "repetitions",
        "weight",
        "set_type",
        "start_time",
    ]

    keys_raw = [
        "category",
        "category_subtype",
    ]

    set_data = [get_value_from_frame(frame, key) for key in keys_value]
    set_data.extend(get_raw_value_from_frame(frame, key) for key in keys_raw)

    # Adjust category based on category_subtype
    if set_data[5] is None:
        set_data[5] = 0 if set_data[6] is not None else None

    return list(set_data)


@dataclass(frozen=True, slots=True)
class _ExerciseTitle:
    """The name a FIT file's ``exercise_title`` message gives to an exercise's code pair.

    Attributes:
        exercise_category: The ``exercise_category`` code.
        exercise_name: The ``exercise_name`` code.
        name: The cleaned step name.
    """

    exercise_category: int
    exercise_name: int
    name: str


def _as_step_name(value: object) -> str | None:
    """Clean a step name typed in a FIT file; the text is only stored, never interpreted.

    Args:
        value: The decoded ``wkt_step_name`` value.

    Returns:
        The name without surrounding whitespace, cut to the column's 250 characters, or None when it is empty.
    """
    if value is None:
        return None
    return str(value).strip()[:_STEP_NAME_MAX_LENGTH].rstrip() or None


def parse_frame_workout_step(
    frame: fitdecode.FitDataMessage,
) -> activity_workout_steps_contracts.ActivityWorkoutStepsCreate:
    """Build a workout step from a FIT workout-step frame.

    Args:
        frame: The decoded FIT data message.

    Returns:
        The workout step.
    """
    keys_value = [
        "message_index",
        "duration_type",
        "duration_value",
        "target_type",
        "target_value",
        "intensity",
        "notes",
        "exercise_weight",
        "weight_display_unit",
    ]

    keys_raw = [
        "exercise_category",
        "exercise_name",
    ]

    workout_set_data = [get_value_from_frame(frame, key) for key in keys_value]
    workout_set_data.extend(get_raw_value_from_frame(frame, key) for key in keys_raw)

    secondary_target_value = None

    if workout_set_data[3] == "swim_stroke":
        if isinstance(workout_set_data[4], str):
            secondary_target_value = workout_set_data[4]
            workout_set_data[4] = None
        elif isinstance(workout_set_data[4], int) and workout_set_data[4] == 255:
            secondary_target_value = "any stroke"
            workout_set_data[4] = None

    if workout_set_data[5] == 7:
        workout_set_data[5] = "active"

    if workout_set_data[9] is None:
        workout_set_data[9] = 0 if workout_set_data[10] is not None else None

    return activity_workout_steps_contracts.ActivityWorkoutStepsCreate(
        message_index=workout_set_data[0] if workout_set_data[0] else 0,
        duration_type=workout_set_data[1] if isinstance(workout_set_data[1], str) else None,
        duration_value=workout_set_data[2],
        target_type=workout_set_data[3] if isinstance(workout_set_data[3], str) else None,
        target_value=workout_set_data[4] if workout_set_data[4] else None,
        intensity=workout_set_data[5] if isinstance(workout_set_data[5], str) else None,
        notes=workout_set_data[6],
        exercise_category=workout_set_data[9],
        exercise_name=workout_set_data[10],
        exercise_weight=workout_set_data[7],
        weight_display_unit=workout_set_data[8],
        secondary_target_value=secondary_target_value,
        name=_as_step_name(get_value_from_frame(frame, "wkt_step_name")),
    )


def parse_frame_exercise_title(frame: fitdecode.FitDataMessage) -> _ExerciseTitle | None:
    """Build an exercise title from a FIT exercise-title frame.

    Args:
        frame: The decoded FIT data message.

    Returns:
        The exercise title, or None when the frame has no step name (missing or blank) or lacks its exercise
        category or exercise name code.
    """
    name = _as_step_name(get_value_from_frame(frame, "wkt_step_name"))
    category = get_raw_value_from_frame(frame, "exercise_category")
    exercise = get_raw_value_from_frame(frame, "exercise_name")
    if name is None or category is None or exercise is None:
        return None
    return _ExerciseTitle(exercise_category=category, exercise_name=exercise, name=name)


def parse_frame_device_settings(frame: fitdecode.FitDataMessage) -> int | None:
    """Extract the active time zone's offset from a FIT device-settings frame.

    The profile gives ``time_offset`` one value per time zone the device keeps and ``active_time_zone`` the index of
    the one in use; a device that keeps one zone writes a single value and no index.

    Args:
        frame: The decoded FIT data message.

    Returns:
        The raw time offset of the active zone, or None when it is absent, invalid or the index names no offset.
    """
    offsets = get_value_from_frame(frame, "time_offset")
    if not isinstance(offsets, tuple):
        return offsets
    zone = get_value_from_frame(frame, "active_time_zone") or 0
    return offsets[zone] if zone < len(offsets) else None


#: The longest step name stored; longer text is cut.
_STEP_NAME_MAX_LENGTH = 250

# Real UTC offsets span UTC-12:00 to UTC+14:00.
_MIN_UTC_OFFSET_SECONDS = -12 * 3600
_MAX_UTC_OFFSET_SECONDS = 14 * 3600


def parse_frame_activity(frame: fitdecode.FitDataMessage) -> int | None:
    """Extract the device UTC offset from a FIT activity frame.

    The activity message carries ``timestamp`` (UTC) and ``local_timestamp``
    (the same instant as local wall-clock time), both in seconds since the
    FIT epoch. Their difference is the device's UTC offset, available even
    when the file has no GPS fix. Raw values keep the subtraction a plain
    integer operation, independent of the tzinfo fitdecode attaches.

    Args:
        frame: The decoded FIT data message.

    Returns:
        The UTC offset in seconds, or None when either timestamp is absent
        or the offset falls outside the real UTC offset range.
    """
    utc_raw = get_raw_value_from_frame(frame, "timestamp")
    local_raw = get_raw_value_from_frame(frame, "local_timestamp")
    if utc_raw is None or local_raw is None:
        return None
    offset = local_raw - utc_raw
    if not _MIN_UTC_OFFSET_SECONDS <= offset <= _MAX_UTC_OFFSET_SECONDS:
        return None
    return offset


def parse_frame_file_id(frame: fitdecode.FitDataMessage) -> FitFileId:
    """Extract the file identification fields from a FIT file-id frame.

    Args:
        frame: The decoded FIT data message.

    Returns:
        The file-id fields as a dict.
    """
    return {
        "type": get_value_from_frame(frame, "type"),
        "manufacturer": get_value_from_frame(frame, "manufacturer"),
        "product": get_value_from_frame(frame, "product"),
        "serial_number": get_value_from_frame(frame, "serial_number"),
        "time_created": get_value_from_frame(frame, "time_created"),
    }


def interpret_time_offset(raw_offset: int | None) -> int | None:
    """Convert a raw FIT time offset from two's complement to a signed value.

    Args:
        raw_offset: The raw offset, possibly unsigned.

    Returns:
        The signed offset, or the input when it is None or already signed.
    """
    # Check for two's complement representation (values > 2^31)
    if raw_offset != 0 and raw_offset is not None and raw_offset > 2**31 - 1:
        return raw_offset - 2**32
    return raw_offset


def get_value_from_frame(frame: fitdecode.FitDataMessage, key: str | int, default: object = None) -> Any:
    """Read a field's value from a FIT frame.

    fitdecode is untyped and a field's value type is set by the FIT profile at decode time (a scaled number, a
    datetime, an enum name or its raw number, a tuple for array fields), so the value is returned as decoded and
    each caller stores it under the type the profile gives that field.

    Args:
        frame: The decoded FIT data message.
        key: The field name or index.
        default: Value returned when the field is missing.

    Returns:
        The field value, or ``default``.
    """
    try:
        value = frame.get_value(key)
        # Explicit None check so a genuine 0 (e.g. 0 m ascent, 0 W power, a lap
        # that truly covered 0 m) survives instead of collapsing to the default.
        return value if value is not None else default
    except KeyError:
        return default


def get_raw_value_from_frame(frame: fitdecode.FitDataMessage, key: str | int, default: object = None) -> Any:
    """Read a field's raw value from a FIT frame, untyped like ``get_value_from_frame``.

    Args:
        frame: The decoded FIT data message.
        key: The field name or index.
        default: Value returned when the field is missing.

    Returns:
        The raw value, or ``default``.
    """
    try:
        raw_value = frame.get_raw_value(key)
        # Same explicit None check as get_value_from_frame, so a genuine 0 (FIT exercise category 0) survives.
        return raw_value if raw_value is not None else default
    except KeyError:
        return default


def convert_coordinates_to_degrees(
    latitude: float | None, longitude: float | None
) -> tuple[float | None, float | None]:
    """Convert FIT semicircle coordinates to degrees.

    Args:
        latitude: Latitude in semicircles, or None.
        longitude: Longitude in semicircles, or None.

    Returns:
        A (latitude, longitude) tuple in degrees; ``(None, None)`` unless both are numbers that convert to a place on
        Earth, so a position the file wrote with a field type it cannot hold costs only that position.
    """
    if not (_is_number(latitude) and _is_number(longitude)):
        return None, None
    lat, lon = latitude * (180 / 2**31), longitude * (180 / 2**31)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None, None
    return lat, lon


def _sub_sport_refines(sport: FitEnum, sub_sport: str) -> bool:
    """Tell whether a FIT sub sport names a more precise type of the same sport.

    Several sub sports are shared by unrelated sports: ``trail`` is written for trail runs and for hikes, ``road`` for
    road runs and road rides, ``mountain`` for MTB rides and mountain hikes. Taken alone they name a type of one sport
    only, so a known sub sport replaces the sport when both types belong to the same ``SPORT_BY_ACTIVITY_TYPE`` sport,
    when the sport has no Endurain type (``training`` + ``yoga``), or when the sport's type belongs to no sport
    (``tennis`` + ``pickleball``).

    Args:
        sport: The frame's FIT sport, a profile name or a raw number.
        sub_sport: The frame's FIT sub sport profile name.

    Returns:
        ``True`` when the sub sport's activity type should replace the sport's.
    """
    sub_sport_id = activity_constants.ACTIVITY_NAME_TO_ID.get(sub_sport.lower())
    if sub_sport_id is None:
        return False
    sport_id = activity_constants.ACTIVITY_NAME_TO_ID.get(sport.lower()) if isinstance(sport, str) else None
    if sport_id is None:
        return True
    sport_group = activity_constants.SPORT_BY_ACTIVITY_TYPE.get(sport_id)
    return sport_group is None or sport_group == activity_constants.SPORT_BY_ACTIVITY_TYPE.get(sub_sport_id)


def resolve_sport(frame: fitdecode.FitDataMessage) -> FitEnum:
    """Resolve the activity type name of a FIT session or lap frame from its sport and sub sport.

    Args:
        frame: The decoded FIT data message.

    Returns:
        The sport name, replaced by the sub sport name where the sub sport is more specific; ``Workout`` when the
        frame names no sport.
    """
    activity_type = get_value_from_frame(frame, "sport", "Workout")
    sub_sport = get_value_from_frame(frame, "sub_sport")
    if sub_sport and sub_sport != "generic":
        if activity_type == "cycling" and sub_sport == "virtual_activity":
            activity_type = "virtual_ride"
        elif activity_type == "running" and sub_sport == "virtual_activity":
            activity_type = "virtual_run"
        elif activity_type == "cycling" and sub_sport == "commuting":
            activity_type = "commuting_ride"
        elif activity_type == "cycling" and sub_sport == "mixed_surface":
            activity_type = "mixed_surface_ride"
        elif activity_type == "generic" and sub_sport == "breathing":
            activity_type = "hiit"
        elif isinstance(sub_sport, str) and _sub_sport_refines(activity_type, sub_sport):
            activity_type = sub_sport
    return activity_type


#: The record fields a developer field can stand in for, by the native field number its description names.
_NATIVE_RECORD_CHANNELS = {
    7: "power",
    3: "heart_rate",
    4: "cadence",
    5: "distance",
    6: "speed",
    13: "temperature",
    2: "altitude",
    78: "altitude",
}

#: The global message number of the FIT ``record`` message.
_RECORD_MESG_NUM = 20


def _as_time(value: object) -> datetime | None:
    """Return a decoded FIT time as timezone-aware UTC, or None for anything else.

    fitdecode leaves a time below the FIT datetime minimum (an unset device clock) as a plain integer.

    Args:
        value: The decoded field value.

    Returns:
        The time in UTC, or None when the value is not a datetime.
    """
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _as_name(value: object) -> str | None:
    """Return a decoded enum value as text, or None when absent.

    Args:
        value: The decoded field value.

    Returns:
        The name, or None.
    """
    return None if value is None else str(value)


def _first_present(frame: fitdecode.FitDataMessage, *keys: str) -> Any:
    """Return the first of the fields that has a value.

    Args:
        frame: The decoded FIT data message.
        *keys: The field names, most preferred first.

    Returns:
        The first value present, or None.
    """
    for key in keys:
        value = get_value_from_frame(frame, key)
        if value is not None:
            return value
    return None


def _is_number(value: object) -> TypeGuard[float]:
    """Return whether a decoded field value is a plain, finite number.

    Args:
        value: The decoded field value.

    Returns:
        True for a finite int or float that is not a bool; NaN and infinity are missing values.
    """
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


@dataclass(slots=True)
class _SessionEntry:
    """One session message and what is assigned to it while the file is read."""

    start_time: datetime
    sport: str | None
    summary: activity_file_import_recording.DeviceSummary
    laps: list[activity_file_import_recording.Lap] = field(default_factory=list)
    lengths: list[activity_file_import_recording.Length] = field(default_factory=list)
    split_summaries: list[activity_file_import_recording.SplitSummary] = field(default_factory=list)
    sets: list[list[object]] = field(default_factory=list)
    climbs: list[activity_climbs_contracts.ActivityClimbsCreate] = field(default_factory=list)


#: The heart-rate sensors a FIT ``device_info`` message names, by its source type and its device type. A device type
#: means nothing without the source type, which decides the profile enum it is read from.
_HEART_RATE_SENSORS: Mapping[tuple[str, str], activity_constants.HeartRateSource] = MappingProxyType(
    {
        ("antplus", "heart_rate"): activity_constants.HeartRateSource.EXTERNAL,
        ("bluetooth_low_energy", "heart_rate"): activity_constants.HeartRateSource.EXTERNAL,
        ("local", "whr"): activity_constants.HeartRateSource.WRIST,
    }
)


@dataclass(slots=True)
class _HeartRateSensors:
    """The heart-rate sensors the file's ``device_info`` messages name, one batch at a time.

    A device lists its sensors in batches of consecutive messages that share a timestamp, and lists its own optical
    sensor even while an external one is connected. So a batch that names an external sensor counts as external
    whatever else it names, and a batch that names no heart-rate sensor does not count. Only the current batch and the
    kinds of the closed ones are kept, however many messages the file holds.

    Attributes:
        batch_time: The current batch's raw timestamp.
        batch_source: What the current batch names so far.
        external_seen: Whether a closed batch was external.
        wrist_seen: Whether a closed batch named the device's own sensor alone.
    """

    batch_time: object = None
    batch_source: activity_constants.HeartRateSource | None = None
    external_seen: bool = False
    wrist_seen: bool = False

    def read(self, frame: fitdecode.FitDataMessage) -> None:
        """Add a ``device_info`` message to its batch; one without a timestamp belongs to the current batch.

        Args:
            frame: The decoded FIT device-info message.
        """
        time = get_raw_value_from_frame(frame, "timestamp")
        if time is not None and time != self.batch_time:
            self._close_batch()
            self.batch_time = time
        sensor = _HEART_RATE_SENSORS.get(
            (get_value_from_frame(frame, "source_type"), get_value_from_frame(frame, "device_type"))
        )
        if self.batch_source is None or sensor is activity_constants.HeartRateSource.EXTERNAL:
            self.batch_source = sensor

    def source(self) -> activity_constants.HeartRateSource | None:
        """Close the last batch and sum up the file.

        Returns:
            The source every batch agrees on, ``MIXED`` when they differ, ``None`` when none names a heart-rate
            sensor.
        """
        self._close_batch()
        if self.external_seen and self.wrist_seen:
            return activity_constants.HeartRateSource.MIXED
        if self.external_seen:
            return activity_constants.HeartRateSource.EXTERNAL
        return activity_constants.HeartRateSource.WRIST if self.wrist_seen else None

    def _close_batch(self) -> None:
        """Count the current batch and start an empty one."""
        if self.batch_source is activity_constants.HeartRateSource.EXTERNAL:
            self.external_seen = True
        elif self.batch_source is activity_constants.HeartRateSource.WRIST:
            self.wrist_seen = True
        self.batch_source = None


class _Untimed[T](TypedDict):
    """An item with no time of its own and how many session messages came before it in the file."""

    after_sessions: int
    item: T


@dataclass(slots=True)
class _FitContent:
    """What one pass over a FIT file collects."""

    limits: activity_file_import_recording.FileLimits = field(default_factory=activity_file_import_recording.FileLimits)
    samples: activity_file_import_recording.SamplesBuilder = field(init=False)
    sessions: list[_SessionEntry] = field(default_factory=list)
    laps: list[activity_file_import_recording.Lap] = field(default_factory=list)
    timed_lengths: list[activity_file_import_recording.Length] = field(default_factory=list)
    untimed_lengths: list[_Untimed[activity_file_import_recording.Length]] = field(default_factory=list)
    split_summaries: list[_Untimed[activity_file_import_recording.SplitSummary]] = field(default_factory=list)
    timed_sets: list[list[object]] = field(default_factory=list)
    untimed_sets: list[_Untimed[list[object]]] = field(default_factory=list)
    climbs: list[activity_climbs_contracts.ActivityClimbsCreate] = field(default_factory=list)
    workout_steps: list[activity_workout_steps_contracts.ActivityWorkoutStepsCreate] = field(default_factory=list)
    exercise_titles: list[_ExerciseTitle] = field(default_factory=list)
    timer_events: list[tuple[datetime, bool]] = field(default_factory=list)
    developer_channels: dict[tuple[int, int], str] = field(default_factory=dict)
    name: str | None = None
    file_id: FitFileId = field(default_factory=FitFileId)
    heart_rate_sensors: _HeartRateSensors = field(default_factory=_HeartRateSensors)
    local_time_offset: int | None = None
    device_time_offset: int | None = None
    multisport: bool = False
    timer_time: float | None = None

    def __post_init__(self) -> None:
        """Start the sample table against the file's limits."""
        self.samples = activity_file_import_recording.SamplesBuilder(self.limits)


def _read_summary(frame: fitdecode.FitDataMessage) -> activity_file_import_recording.DeviceSummary:
    """Read the totals a FIT session message reports.

    Args:
        frame: The decoded FIT session message.

    Returns:
        The device summary, with ``None`` for every field the message leaves out.
    """
    start_lat, start_lon = convert_coordinates_to_degrees(
        get_value_from_frame(frame, "start_position_lat"), get_value_from_frame(frame, "start_position_long")
    )
    return activity_file_import_recording.DeviceSummary(
        total_elapsed_time=get_value_from_frame(frame, "total_elapsed_time"),
        total_timer_time=get_value_from_frame(frame, "total_timer_time"),
        distance=get_value_from_frame(frame, "total_distance"),
        calories=get_value_from_frame(frame, "total_calories"),
        avg_heart_rate=get_value_from_frame(frame, "avg_heart_rate"),
        max_heart_rate=get_value_from_frame(frame, "max_heart_rate"),
        avg_cadence=get_value_from_frame(frame, "avg_cadence"),
        max_cadence=get_value_from_frame(frame, "max_cadence"),
        avg_fractional_cadence=get_value_from_frame(frame, "avg_fractional_cadence"),
        max_fractional_cadence=get_value_from_frame(frame, "max_fractional_cadence"),
        avg_power=get_value_from_frame(frame, "avg_power"),
        max_power=get_value_from_frame(frame, "max_power"),
        normalized_power=get_value_from_frame(frame, "normalized_power"),
        avg_speed=_first_present(frame, "enhanced_avg_speed", "avg_speed"),
        max_speed=_first_present(frame, "enhanced_max_speed", "max_speed"),
        total_ascent=get_value_from_frame(frame, "total_ascent"),
        total_descent=get_value_from_frame(frame, "total_descent"),
        total_cycles=get_value_from_frame(frame, "total_cycles"),
        pool_length=get_value_from_frame(frame, "pool_length") or None,
        pool_length_unit=_as_name(get_value_from_frame(frame, "pool_length_unit")),
        workout_feeling=get_value_from_frame(frame, "workout_feel"),
        # Polar writes workout_rpe=0 when no RPE was entered; the field is 10-100.
        workout_rpe=get_value_from_frame(frame, "workout_rpe") or None,
        start_lat=start_lat,
        start_lon=start_lon,
    )


def _read_lap(frame: fitdecode.FitDataMessage, start_time: datetime) -> activity_file_import_recording.Lap:
    """Read a FIT lap message.

    Args:
        frame: The decoded FIT lap message.
        start_time: The lap's start time.

    Returns:
        The lap.
    """
    start_lat, start_lon = convert_coordinates_to_degrees(
        get_value_from_frame(frame, "start_position_lat"), get_value_from_frame(frame, "start_position_long")
    )
    end_lat, end_lon = convert_coordinates_to_degrees(
        get_value_from_frame(frame, "end_position_lat"), get_value_from_frame(frame, "end_position_long")
    )
    return activity_file_import_recording.Lap(
        start_time=start_time,
        start_position_lat=start_lat,
        start_position_long=start_lon,
        end_position_lat=end_lat,
        end_position_long=end_lon,
        total_elapsed_time=get_value_from_frame(frame, "total_elapsed_time"),
        total_timer_time=get_value_from_frame(frame, "total_timer_time"),
        total_distance=get_value_from_frame(frame, "total_distance"),
        total_cycles=get_value_from_frame(frame, "total_cycles"),
        total_calories=get_value_from_frame(frame, "total_calories"),
        avg_heart_rate=get_value_from_frame(frame, "avg_heart_rate"),
        max_heart_rate=get_value_from_frame(frame, "max_heart_rate"),
        avg_cadence=get_value_from_frame(frame, "avg_cadence"),
        max_cadence=get_value_from_frame(frame, "max_cadence"),
        avg_fractional_cadence=get_value_from_frame(frame, "avg_fractional_cadence"),
        max_fractional_cadence=get_value_from_frame(frame, "max_fractional_cadence"),
        avg_power=get_value_from_frame(frame, "avg_power"),
        max_power=get_value_from_frame(frame, "max_power"),
        normalized_power=get_value_from_frame(frame, "normalized_power"),
        total_work=get_value_from_frame(frame, "total_work"),
        total_ascent=get_value_from_frame(frame, "total_ascent"),
        total_descent=get_value_from_frame(frame, "total_descent"),
        avg_speed=_first_present(frame, "enhanced_avg_speed", "avg_speed"),
        max_speed=_first_present(frame, "enhanced_max_speed", "max_speed"),
        min_altitude=get_value_from_frame(frame, "enhanced_min_altitude"),
        max_altitude=get_value_from_frame(frame, "enhanced_max_altitude"),
        intensity=_as_name(get_value_from_frame(frame, "intensity")),
        lap_trigger=_as_name(get_value_from_frame(frame, "lap_trigger")),
        sport=_as_name(get_value_from_frame(frame, "sport")),
        sub_sport=_as_name(get_value_from_frame(frame, "sub_sport")),
        avg_vertical_oscillation=get_value_from_frame(frame, "avg_vertical_oscillation"),
        avg_stance_time=get_value_from_frame(frame, "avg_stance_time"),
        avg_vertical_ratio=get_value_from_frame(frame, "avg_vertical_ratio"),
        avg_step_length=get_value_from_frame(frame, "avg_step_length"),
        wkt_step_index=get_value_from_frame(frame, "wkt_step_index"),
    )


def _read_length(frame: fitdecode.FitDataMessage) -> activity_file_import_recording.Length:
    """Read a FIT pool-length message.

    Args:
        frame: The decoded FIT length message.

    Returns:
        The length; a field the message leaves out or writes as an invalid value is ``None``.
    """
    timer_time = get_value_from_frame(frame, "total_timer_time")
    return activity_file_import_recording.Length(
        message_index=get_value_from_frame(frame, "message_index"),
        start_time=_as_time(get_value_from_frame(frame, "start_time")),
        total_elapsed_time=get_value_from_frame(frame, "total_elapsed_time"),
        total_timer_time=timer_time if _is_number(timer_time) else None,
        total_strokes=get_value_from_frame(frame, "total_strokes"),
        avg_speed=get_value_from_frame(frame, "avg_speed"),
        swim_stroke=_as_name(get_value_from_frame(frame, "swim_stroke")),
        avg_swimming_cadence=get_value_from_frame(frame, "avg_swimming_cadence"),
        length_type=_as_name(get_value_from_frame(frame, "length_type")),
    )


#: The climbing fields of the FIT ``split`` message, by number: the FIT profile has them since 21.217, and
#: ``fitdecode`` ships an older one that names none of them.
_CLIMB_GRADING_SCALE_FIELD = 69
_CLIMB_GRADE_VALUE_FIELD = 70
_CLIMB_STATUS_FIELD = 71
_CLIMB_FALLS_FIELD = 72
_CLIMB_SEND_FIELD = 73

#: Whether each FIT ``split_status`` is a completed climb: failure, success, climb attempted and climb completed.
_CLIMB_COMPLETED = {0: False, 1: True, 2: False, 3: True}

#: The grading scales by their FIT code.
_CLIMB_SCALES = {scale.stored: scale for scale in activity_climbs_constants.ClimbGradeScale}

#: The largest grade code the database holds; the longest scale has under a hundred.
_MAX_GRADE_CODE = 2**15 - 1


def _read_climb(
    frame: fitdecode.FitDataMessage, start_time: datetime
) -> activity_climbs_contracts.ActivityClimbsCreate:
    """Read the climb a FIT split message holds.

    Args:
        frame: The decoded FIT split message, of type ``climb_active``.
        start_time: When the climb started, UTC.

    Returns:
        The climb; a field the message leaves out, or whose value the profile does not define, is ``None``.
    """

    def whole(field_number: int, maximum: int) -> int | None:
        value = get_raw_value_from_frame(frame, field_number)
        return value if isinstance(value, int) and 0 <= value <= maximum else None

    duration = _first_present(frame, "total_timer_time", "total_elapsed_time")
    plausible = _is_number(duration) and 0 <= duration <= activity_file_import_recording.MAX_SESSION_SECONDS
    scale = _CLIMB_SCALES.get(get_raw_value_from_frame(frame, _CLIMB_GRADING_SCALE_FIELD))
    sent = whole(_CLIMB_SEND_FIELD, 1)
    return activity_climbs_contracts.ActivityClimbsCreate(
        start_time=start_time,
        duration=float(duration) if plausible else None,
        grade_scale=scale,
        # A grade code means nothing without the scale it is on.
        grade_code=None if scale is None else whole(_CLIMB_GRADE_VALUE_FIELD, _MAX_GRADE_CODE),
        completed=_CLIMB_COMPLETED.get(get_raw_value_from_frame(frame, _CLIMB_STATUS_FIELD)),
        sent=None if sent is None else bool(sent),
        falls=whole(_CLIMB_FALLS_FIELD, activity_constants.MAX_WHOLE),
    )


def _read_record(frame: fitdecode.FitDataMessage, content: _FitContent) -> None:
    """Append a FIT record message to the sample table; a record with no usable timestamp is skipped.

    Args:
        frame: The decoded FIT record message.
        content: What the file has yielded so far.
    """
    time = _as_time(get_value_from_frame(frame, "timestamp"))
    if time is None:
        return
    lat, lon = convert_coordinates_to_degrees(
        get_value_from_frame(frame, "position_lat"), get_value_from_frame(frame, "position_long")
    )
    if lat is None or lon is None:
        lat = lon = None
    cadence = get_value_from_frame(frame, "cadence")
    if cadence is not None:
        cadence = float(cadence) + (get_value_from_frame(frame, "fractional_cadence") or 0)
    channels: dict[str, Any] = {
        "altitude": get_value_from_frame(frame, "enhanced_altitude"),
        "distance": get_value_from_frame(frame, "distance"),
        "speed": _first_present(frame, "enhanced_speed", "speed"),
        "heart_rate": get_value_from_frame(frame, "heart_rate"),
        "cadence": cadence,
        "power": get_value_from_frame(frame, "power"),
        "temperature": get_value_from_frame(frame, "temperature"),
    }
    for data in frame.fields:
        if data.field_type != "devfield":
            continue
        channel = content.developer_channels.get((data.field.dev_data_index, data.field.def_num))
        if channel is not None and channels[channel] is None and _is_number(data.value):
            channels[channel] = float(data.value) if channel in {"cadence"} else data.value
    for channel in ("heart_rate", "power"):
        value = channels[channel]
        channels[channel] = int(value) if _is_number(value) else None
    if channels["temperature"] is not None:
        channels["temperature"] = float(channels["temperature"])
    content.samples.append(time, lat=lat, lon=lon, **channels)


def _read_field_description(frame: fitdecode.FitDataMessage, content: _FitContent) -> None:
    """Remember which record channel a developer field fills.

    Args:
        frame: The decoded FIT field-description message.
        content: What the file has yielded so far.
    """
    if get_raw_value_from_frame(frame, "native_mesg_num") != _RECORD_MESG_NUM:
        return
    channel = _NATIVE_RECORD_CHANNELS.get(get_raw_value_from_frame(frame, "native_field_num"))
    index = get_raw_value_from_frame(frame, "developer_data_index")
    number = get_raw_value_from_frame(frame, "field_definition_number")
    if channel is not None and index is not None and number is not None:
        if (index, number) not in content.developer_channels:
            content.limits.count_field_description()
        content.developer_channels[(index, number)] = channel


def _read_message(frame: fitdecode.FitDataMessage, content: _FitContent) -> None:
    """Route one FIT data message into what the file yields.

    Args:
        frame: The decoded FIT data message.
        content: What the file has yielded so far.

    Raises:
        InvalidInputError: When a session has no start time or the file passes a limit.
    """
    name = frame.name
    if name == "record":
        _read_record(frame, content)
    elif name == "session":
        start_time = _as_time(get_value_from_frame(frame, "start_time"))
        if start_time is None:
            raise core_exceptions.InvalidInputError("A FIT session has no start time")
        content.limits.count_session()
        content.sessions.append(
            _SessionEntry(
                start_time=start_time,
                sport=_as_name(resolve_sport(frame)),
                summary=_read_summary(frame),
            )
        )
    elif name == "lap":
        start_time = _as_time(get_value_from_frame(frame, "start_time"))
        if start_time is not None:
            content.limits.count_lap()
            content.laps.append(_read_lap(frame, start_time))
    elif name == "length":
        content.limits.count_length()
        length = _read_length(frame)
        if length.start_time is None:
            content.untimed_lengths.append({"after_sessions": len(content.sessions), "item": length})
        else:
            content.timed_lengths.append(length)
    elif name in {"split_summary", "unknown_313"}:
        content.limits.count_split_summary()
        content.split_summaries.append(
            {
                "after_sessions": len(content.sessions),
                "item": activity_file_import_recording.SplitSummary(
                    split_type=_as_name(get_value_from_frame(frame, "split_type")),
                    total_timer_time=get_value_from_frame(frame, "total_timer_time"),
                ),
            }
        )
    elif name == "set":
        content.limits.count_set()
        set_data = parse_frame_set(frame)
        if _as_time(set_data[4]) is None:
            content.untimed_sets.append({"after_sessions": len(content.sessions), "item": set_data})
        else:
            content.timed_sets.append(set_data)
    elif name == "split":
        start_time = _as_time(get_value_from_frame(frame, "start_time"))
        if start_time is not None and get_value_from_frame(frame, "split_type") == "climb_active":
            content.limits.count_climb()
            content.climbs.append(_read_climb(frame, start_time))
    elif name == "workout_step":
        content.limits.count_workout_step()
        content.workout_steps.append(parse_frame_workout_step(frame))
    elif name == "exercise_title":
        title = parse_frame_exercise_title(frame)
        if title is not None:
            content.limits.count_exercise_title()
            content.exercise_titles.append(title)
    elif name == "event":
        _read_timer_event(frame, content)
    elif name == "workout":
        workout_name = get_value_from_frame(frame, "wkt_name")
        content.name = (
            workout_name if workout_name and workout_name != activity_constants.DEFAULT_ACTIVITY_NAME else None
        )
    elif name == "field_description":
        _read_field_description(frame, content)
    elif name == "file_id":
        content.file_id = parse_frame_file_id(frame)
    elif name == "device_info":
        content.heart_rate_sensors.read(frame)
    elif name == "activity":
        content.local_time_offset = parse_frame_activity(frame)
        content.multisport = get_value_from_frame(frame, "type") == "auto_multi_sport"
        content.timer_time = get_value_from_frame(frame, "total_timer_time")
    elif name == "device_settings":
        content.device_time_offset = interpret_time_offset(parse_frame_device_settings(frame))


def _read_timer_event(frame: fitdecode.FitDataMessage, content: _FitContent) -> None:
    """Remember a timer start or stop event.

    Args:
        frame: The decoded FIT event message.
        content: What the file has yielded so far.
    """
    if get_value_from_frame(frame, "event") != "timer":
        return
    time = _as_time(get_value_from_frame(frame, "timestamp"))
    event_type = get_value_from_frame(frame, "event_type")
    if time is None:
        return
    if event_type in {"stop_all", "stop"}:
        content.limits.count_timer_event()
        content.timer_events.append((time, True))
    elif event_type == "start":
        content.limits.count_timer_event()
        content.timer_events.append((time, False))


def _pauses(
    events: list[tuple[datetime, bool]], starts: list[datetime]
) -> list[list[activity_file_import_recording.Pause]]:
    """Pair the timer stops with the starts that follow them, inside each session's window.

    Args:
        events: The timer events as (time, is_stop), in time order.
        starts: The session start times in time order.

    Returns:
        The pauses of each session; a stop with no later start in its window is not a pause.
    """
    pauses: list[list[activity_file_import_recording.Pause]] = [[] for _ in starts]
    pending: list[datetime | None] = [None for _ in starts]
    for time, is_stop in events:
        owner = _owner(starts, time)
        if is_stop:
            if pending[owner] is None:
                pending[owner] = time
        elif (stopped := pending[owner]) is not None:
            pauses[owner].append(activity_file_import_recording.Pause(start=stopped, end=time))
            pending[owner] = None
    return pauses


def _owner(starts: list[datetime], time: datetime) -> int:
    """Return the index of the session whose window holds a time.

    Args:
        starts: The session start times in time order.
        time: The instant to place; one before the first start goes to the first session.

    Returns:
        The session index.
    """
    return max(bisect.bisect_right(starts, time) - 1, 0)


def _file_order_owner(after_sessions: int, session_count: int) -> int:
    """Return the file-order index of the session an untimed message belongs to.

    Args:
        after_sessions: How many session messages came before the message.
        session_count: The number of session messages in the file.

    Returns:
        The first session message after it, or the last session when none follows.
    """
    return min(after_sessions, session_count - 1)


def _window_end(entry: _SessionEntry, next_start: datetime | None) -> tuple[datetime | None, bool]:
    """Return where a session's records end, and whether a record on that instant is still the session's.

    A session runs to its own end (start plus elapsed time, inclusive): records the device wrote after it ended
    belong to no session. A next session starting sooner cuts it at that start, exclusive. A session without an
    elapsed time, or with a zero one, runs to the next start, or to the end of the file.

    Args:
        entry: The session.
        next_start: When the next session starts, ``None`` for the last one.

    Returns:
        The end instant (``None`` for the end of the file) and whether it is inclusive.
    """
    elapsed = entry.summary.total_elapsed_time
    own_end = entry.start_time + timedelta(seconds=elapsed) if elapsed else None
    if own_end is not None and (next_start is None or own_end < next_start):
        return own_end, True
    return next_start, False


def _named_workout_steps(
    content: _FitContent,
) -> tuple[activity_workout_steps_contracts.ActivityWorkoutStepsCreate, ...]:
    """Give each workout step the name the file holds for it.

    A step keeps its own ``wkt_step_name`` when it has one. Otherwise it takes the name of the exercise title with the
    same exercise category and exercise name codes (the first such title when the file repeats a pair): an exercise
    title's ``message_index`` numbers the titles, not the steps, so the code pair is the only link between them.

    Args:
        content: What the file yielded.

    Returns:
        The workout steps, named where the file names them.
    """
    titles: dict[tuple[int, int], str] = {}
    for title in content.exercise_titles:
        titles.setdefault((title.exercise_category, title.exercise_name), title.name)
    return tuple(
        step
        if step.name is not None or step.exercise_category is None or step.exercise_name is None
        else step.model_copy(update={"name": titles.get((step.exercise_category, step.exercise_name))})
        for step in content.workout_steps
    )


def _build_sessions(
    content: _FitContent, samples: activity_file_import_recording.Samples
) -> tuple[activity_file_import_recording.Session, ...]:
    """Cut the file's data into one session per session message.

    Args:
        content: What the file has yielded.
        samples: The file's time-ordered sample table.

    Returns:
        The sessions, in time order.
    """
    entries = content.sessions
    file_order = sorted(range(len(entries)), key=lambda i: entries[i].start_time)
    position = {file_index: time_index for time_index, file_index in enumerate(file_order)}
    ordered = [entries[i] for i in file_order]
    starts = [entry.start_time for entry in ordered]

    for lap in content.laps:
        ordered[_owner(starts, lap.start_time)].laps.append(lap)
    for length in content.timed_lengths:
        if length.start_time is not None:
            ordered[_owner(starts, length.start_time)].lengths.append(length)
    for set_data in content.timed_sets:
        set_time = _as_time(set_data[4])
        if set_time is not None:
            ordered[_owner(starts, set_time)].sets.append(set_data)
    for climb in content.climbs:
        ordered[_owner(starts, climb.start_time)].climbs.append(climb)
    for untimed_length in content.untimed_lengths:
        owner = position[_file_order_owner(untimed_length["after_sessions"], len(entries))]
        ordered[owner].lengths.append(untimed_length["item"])
    for summary in content.split_summaries:
        owner = position[_file_order_owner(summary["after_sessions"], len(entries))]
        ordered[owner].split_summaries.append(summary["item"])
    for untimed_set in content.untimed_sets:
        owner = position[_file_order_owner(untimed_set["after_sessions"], len(entries))]
        ordered[owner].sets.append(untimed_set["item"])

    pauses = _pauses(sorted(content.timer_events, key=lambda event: event[0]), starts)
    # A workout step belongs to the first session whose laps the device recorded in it; one no lap names stays with
    # the first session.
    steps = _named_workout_steps(content)
    step_owner: dict[int, int] = {}
    for index, entry in enumerate(ordered):
        for lap in entry.laps:
            if lap.wkt_step_index is not None:
                step_owner.setdefault(lap.wkt_step_index, index)
    sessions = []
    for index, entry in enumerate(ordered):
        end, end_inclusive = _window_end(entry, starts[index + 1] if index + 1 < len(starts) else None)
        sessions.append(
            activity_file_import_recording.Session(
                sport=entry.sport,
                start_time=entry.start_time,
                samples=activity_file_import_recording.samples_between(
                    samples, starts[index], end, end_inclusive=end_inclusive
                ),
                pauses=tuple(pauses[index]),
                laps=tuple(entry.laps),
                lengths=tuple(entry.lengths),
                split_summaries=tuple(entry.split_summaries),
                sets=tuple(entry.sets),
                climbs=tuple(entry.climbs),
                workout_steps=tuple(step for step in steps if step_owner.get(step.message_index, 0) == index),
                summary=entry.summary,
            )
        )
    return tuple(sessions)


def _drop_empty_duplicates(content: _FitContent) -> None:
    """Drop a session of no duration that starts in the same second as another one.

    The items with no time of their own are placed by how many sessions came before them, so that count is lowered for
    each dropped session before them.

    Args:
        content: What the file holds.
    """
    kept: dict[datetime, int] = {}
    for index, entry in enumerate(content.sessions):
        other = kept.get(entry.start_time)
        if other is None or not content.sessions[other].summary.total_elapsed_time:
            kept[entry.start_time] = index
    dropped = [
        index
        for index, entry in enumerate(content.sessions)
        if kept[entry.start_time] != index and not entry.summary.total_elapsed_time
    ]
    if not dropped:
        return
    untimed = (*content.untimed_lengths, *content.split_summaries, *content.untimed_sets)
    for item in untimed:
        item["after_sessions"] -= sum(index < item["after_sessions"] for index in dropped)
    content.sessions = [entry for index, entry in enumerate(content.sessions) if index not in dropped]


#: The largest value of a FIT time: the profile writes ``date_time`` and ``local_date_time`` as a uint32 of seconds.
_MAX_FIT_TIME = 0xFFFFFFFF


class _Processor(fitdecode.DefaultDataProcessor):
    """``fitdecode``'s default processor, refusing a time the FIT format cannot hold.

    A field definition may give a time field any base type; ``fitdecode`` converts the value with
    ``datetime.fromtimestamp``, which raises ``OSError`` or ``OverflowError`` on a value past the uint32 range.
    """

    @staticmethod
    def _check_time(field_data: Any) -> None:
        """Refuse a time value that is not a uint32.

        Args:
            field_data: The field as ``fitdecode`` decoded it.

        Raises:
            InvalidInputError: When the value is not a whole number within the uint32 range.
        """
        value = field_data.value
        if value is not None and not (isinstance(value, int) and 0 <= value <= _MAX_FIT_TIME):
            raise core_exceptions.InvalidInputError("The FIT file has a time the FIT format cannot hold")

    def process_type_date_time(self, reader: fitdecode.FitReader, field_data: Any) -> None:
        """Convert a ``date_time`` field once it is a time the format can hold.

        Args:
            reader: The reader decoding the file.
            field_data: The field.

        Raises:
            InvalidInputError: When the value is not a uint32.
        """
        self._check_time(field_data)
        super().process_type_date_time(reader, field_data)

    def process_type_local_date_time(self, reader: fitdecode.FitReader, field_data: Any) -> None:
        """Convert a ``local_date_time`` field once it is a time the format can hold.

        Args:
            reader: The reader decoding the file.
            field_data: The field.

        Raises:
            InvalidInputError: When the value is not a uint32.
        """
        self._check_time(field_data)
        super().process_type_local_date_time(reader, field_data)


def _frames(source: BinaryIO) -> Iterator[fitdecode.FitChunk]:
    """Read the frames of a FIT file.

    Args:
        source: The open file.

    Yields:
        Each frame, as ``fitdecode`` reads it.

    Raises:
        InvalidInputError: When the file is damaged.
    """
    try:
        yield from fitdecode.FitReader(source, processor=_Processor())
    except (fitdecode.FitError, TypeError, AssertionError, struct.error) as err:
        # fitdecode validates the file's structure with ``assert``, so a damaged header or chunk raises AssertionError
        # rather than FitError; it raises TypeError for a field size its type cannot hold, and struct.error for a file
        # that ends inside a header it unpacks. The uploader's file is the problem either way, so a retry reaches the
        # same verdict.
        raise core_exceptions.InvalidInputError("Can't parse FIT file") from err


def read_file_type(head: bytes) -> FitEnum | None:
    """Read what kind of FIT file the first bytes of one say it is, without reading the file.

    The file-id message comes first, or after a few others in some of the files a watch writes about itself.

    Args:
        head: The first bytes of the file.

    Returns:
        The type: ``"activity"``, another name of the FIT profile, or the number of a type the profile does not name.
        ``None`` when the bytes are not a readable FIT file or do not say.
    """
    try:
        for frame in _frames(io.BytesIO(head)):
            if isinstance(frame, fitdecode.FitDataMessage) and frame.name == "file_id":
                return parse_frame_file_id(frame)["type"]
    except core_exceptions.InvalidInputError:
        return None
    return None


def decode_fit(path: str) -> activity_file_import_recording.Recording:
    """Decode a FIT file into a recording, with no math.

    Args:
        path: Path of the FIT file.

    Returns:
        The recording; one session per FIT session message, in time order.

    Raises:
        InvalidInputError: When the file is not a readable FIT file, holds no session, has a session with no start
            time, has two sessions that start together, or passes a file limit.
        ProcessingError: When the file cannot be read.
    """
    content = _FitContent()
    try:
        with open(path, "rb") as fit_file:
            for frame in _frames(fit_file):
                if isinstance(frame, fitdecode.FitDataMessage):
                    _read_message(frame, content)
    except OSError as err:
        raise core_exceptions.ProcessingError("Can't read FIT file") from err

    if not content.sessions:
        raise core_exceptions.NoActivityInFileError("The FIT file has no session")
    _drop_empty_duplicates(content)
    starts = [entry.start_time for entry in content.sessions]
    if len(set(starts)) != len(starts):
        raise core_exceptions.InvalidInputError("Two sessions of the FIT file start at the same time")
    samples = content.samples.build()
    manufacturer = content.file_id.get("manufacturer")
    product = content.file_id.get("product")
    return activity_file_import_recording.Recording(
        format="fit",
        sessions=_build_sessions(content, samples),
        name=content.name,
        manufacturer=None if manufacturer is None else str(manufacturer),
        product=None if product is None else str(product),
        local_time_offset=content.local_time_offset,
        device_time_offset=content.device_time_offset,
        multisport=content.multisport,
        timer_time=content.timer_time,
        heart_rate_source=content.heart_rate_sensors.source(),
    )
