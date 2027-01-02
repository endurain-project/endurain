"""The canonical recording every activity file decoder produces.

A decoder (``gpx_decoder``, ``tcx_decoder``, ``fit_decoder``) reads one file into a :class:`Recording` and does no
math: it keeps what the file says, with ``None`` for anything the file leaves out or writes as an unusable value, and
never invents a zero or a placeholder. Laps, lengths, split summaries and device summaries hold that themselves: a
value that is not a number within its field's plausible range becomes ``None``. ``assembly`` turns a recording into the
activities ingestion stores, and the encoders write one back out as a file.

A file holds one or more sessions. A session's samples are one aligned column per channel (one row per recorded
instant, in time order) rather than one object per sample, which keeps a long file small in memory and maps directly
onto arrays.
"""

import bisect
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_climbs.contracts as activity_climbs_contracts
import modules.activities.activity_file_import.xml_values as activity_file_import_xml_values
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_workout_steps.contracts as activity_workout_steps_contracts

#: The longest a session may last, in seconds: the whole days its samples' millisecond offsets can hold (24 days), so
#: multi-day ultras and expedition recordings fit.
MAX_SESSION_SECONDS = activity_streams_constants.MAX_OFFSET_MS // 1000 // 86_400 * 86_400

#: The fastest speed in metres per second any sport records.
MAX_SPEED = 50.0

#: The most power in watts a rider can produce: elite track sprint peaks are about 2,500 W, so a higher sample is a
#: glitch that would otherwise dominate the normalized, average and maximum power.
MAX_POWER = 3_000

#: The farthest a session can go in metres: its longest duration at the fastest speed.
MAX_DISTANCE = MAX_SESSION_SECONDS * MAX_SPEED

#: The slowest pace in seconds per metre: one metre in the longest a session may last. A slower one, from a distance of
#: a fraction of a metre, is no pace.
MAX_PACE = float(MAX_SESSION_SECONDS)

_TIME = (0, MAX_SESSION_SECONDS)
_DISTANCE = (0, MAX_DISTANCE)
_SPEED = (0, MAX_SPEED)
_WHOLE = (0, activity_constants.MAX_WHOLE)
_HEART_RATE = (activity_file_import_xml_values.MIN_HEART_RATE, activity_file_import_xml_values.MAX_HEART_RATE)
_CADENCE = (0, activity_file_import_xml_values.MAX_CADENCE)
_FRACTION = (0, 1)
_POWER = (0, MAX_POWER)
_ALTITUDE = (activity_file_import_xml_values.MIN_ALTITUDE, activity_file_import_xml_values.MAX_ALTITUDE)
_LATITUDE = (-90, 90)
_LONGITUDE = (-180, 180)
_RATING = (0, 100)


def _drop_implausible(item: object, ranges: Mapping[str, tuple[float, float]]) -> None:
    """Set each field of a frozen summary to ``None`` unless it is a number within its range.

    Args:
        item: The lap, length or summary, as its dataclass builds it.
        ranges: Each numeric field's lowest and highest plausible value.
    """
    for name, (low, high) in ranges.items():
        value = getattr(item, name)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int | float) or not low <= value <= high:
            object.__setattr__(item, name, None)


#: The most samples one file may hold: about 5.8 days at one sample per second.
MAX_SAMPLES_PER_FILE = activity_streams_constants.MAX_SAMPLES_PER_ACTIVITY

#: The most sessions one file may hold.
MAX_SESSIONS_PER_FILE = 100

#: The most laps one file may hold: a lap every 100 metres of a 1,000 km ride is 10,000.
MAX_LAPS_PER_FILE = 10_000

#: The most pool lengths one file may hold: 100 sessions of a few hundred lengths each.
MAX_LENGTHS_PER_FILE = 50_000

#: The most workout sets one file may hold.
MAX_SETS_PER_FILE = 50_000

#: The most climbs one file may hold.
MAX_CLIMBS_PER_FILE = 10_000

#: The most workout steps one file may hold: a workout of a few dozen steps repeats them by reference.
MAX_WORKOUT_STEPS_PER_FILE = 10_000

#: The most timer start and stop events one file may hold: a pause is two, so this is 50,000 pauses.
MAX_TIMER_EVENTS_PER_FILE = 100_000

#: The most exercise titles one file may hold.
MAX_EXERCISE_TITLES_PER_FILE = 10_000

#: The most split summaries one file may hold.
MAX_SPLIT_SUMMARIES_PER_FILE = 10_000

#: The most developer field descriptions one file may hold: real files describe a few dozen.
MAX_FIELD_DESCRIPTIONS_PER_FILE = 1_000

#: How deep the elements of an XML file (GPX, TCX) may nest: real files nest under ten levels.
MAX_XML_DEPTH = 100

type FileFormat = Literal["gpx", "tcx", "fit"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Samples:
    """One session's sample table, one row per recorded instant in time order.

    Every column has one entry per row. A channel the device did not record at an instant is ``None`` there.

    Attributes:
        time: When each sample was recorded, timezone-aware UTC, with the file's sub-second precision.
        lat: Latitude in degrees.
        lon: Longitude in degrees.
        altitude: Altitude in metres.
        distance: Cumulative distance in metres as the device recorded it.
        speed: Speed in metres per second as the device recorded it.
        heart_rate: Heart rate in beats per minute.
        cadence: Cadence in the device's native unit: revolutions per minute, a single leg's rate for running,
            with any fractional part folded in.
        power: Power in watts.
        temperature: Temperature in degrees Celsius.
    """

    time: tuple[datetime, ...] = ()
    lat: tuple[float | None, ...] = ()
    lon: tuple[float | None, ...] = ()
    altitude: tuple[float | None, ...] = ()
    distance: tuple[float | None, ...] = ()
    speed: tuple[float | None, ...] = ()
    heart_rate: tuple[int | None, ...] = ()
    cadence: tuple[float | None, ...] = ()
    power: tuple[int | None, ...] = ()
    temperature: tuple[float | None, ...] = ()

    def __len__(self) -> int:
        """Return the number of rows.

        Returns:
            The row count.
        """
        return len(self.time)

    def rows(self, first: int, last: int) -> Samples:
        """Return the rows from ``first`` up to, not including, ``last``.

        Args:
            first: The index of the first row to keep.
            last: The index where the range ends.

        Returns:
            The rows in the range.
        """
        return Samples(
            time=self.time[first:last],
            lat=self.lat[first:last],
            lon=self.lon[first:last],
            altitude=self.altitude[first:last],
            distance=self.distance[first:last],
            speed=self.speed[first:last],
            heart_rate=self.heart_rate[first:last],
            cadence=self.cadence[first:last],
            power=self.power[first:last],
            temperature=self.temperature[first:last],
        )


class FileLimits:
    """Counts what one file decodes and refuses a file past a limit.

    The count runs as the file is decoded, so a file over :data:`MAX_SAMPLES_PER_FILE`, :data:`MAX_SESSIONS_PER_FILE`,
    :data:`MAX_LAPS_PER_FILE`, :data:`MAX_LENGTHS_PER_FILE`, :data:`MAX_SETS_PER_FILE`,
    :data:`MAX_CLIMBS_PER_FILE`, :data:`MAX_WORKOUT_STEPS_PER_FILE`, :data:`MAX_TIMER_EVENTS_PER_FILE`,
    :data:`MAX_EXERCISE_TITLES_PER_FILE`, :data:`MAX_SPLIT_SUMMARIES_PER_FILE` or
    :data:`MAX_FIELD_DESCRIPTIONS_PER_FILE` is refused before the excess is held in memory, and an XML file nested past
    :data:`MAX_XML_DEPTH` before its open elements are. A decoder makes one per file and shares it between that file's
    sample builders.
    """

    def __init__(self) -> None:
        """Start every count at zero."""
        self._counts = dict.fromkeys(
            (
                "samples",
                "sessions",
                "laps",
                "lengths",
                "sets",
                "climbs",
                "workout steps",
                "timer events",
                "exercise titles",
                "split summaries",
                "field descriptions",
            ),
            0,
        )

    def _count(self, kind: str, maximum: int) -> None:
        """Count one more of a kind.

        Args:
            kind: What is counted, as the refusal names it.
            maximum: The most of that kind one file may hold.

        Raises:
            InvalidInputError: When the file passes the limit.
        """
        self._counts[kind] += 1
        if self._counts[kind] > maximum:
            raise core_exceptions.InvalidInputError(
                f"The file holds more than {maximum} {kind}, the most one file may hold"
            )

    def count_sample(self) -> None:
        """Count one more sample.

        Raises:
            InvalidInputError: When the file passes the sample limit.
        """
        self._count("samples", MAX_SAMPLES_PER_FILE)

    def count_session(self) -> None:
        """Count one more session.

        Raises:
            InvalidInputError: When the file passes the session limit.
        """
        self._count("sessions", MAX_SESSIONS_PER_FILE)

    def count_lap(self) -> None:
        """Count one more lap.

        Raises:
            InvalidInputError: When the file passes the lap limit.
        """
        self._count("laps", MAX_LAPS_PER_FILE)

    def count_length(self) -> None:
        """Count one more pool length.

        Raises:
            InvalidInputError: When the file passes the length limit.
        """
        self._count("lengths", MAX_LENGTHS_PER_FILE)

    def count_set(self) -> None:
        """Count one more workout set.

        Raises:
            InvalidInputError: When the file passes the set limit.
        """
        self._count("sets", MAX_SETS_PER_FILE)

    def count_climb(self) -> None:
        """Count one more climb.

        Raises:
            InvalidInputError: When the file passes the climb limit.
        """
        self._count("climbs", MAX_CLIMBS_PER_FILE)

    def count_workout_step(self) -> None:
        """Count one more workout step.

        Raises:
            InvalidInputError: When the file passes the workout step limit.
        """
        self._count("workout steps", MAX_WORKOUT_STEPS_PER_FILE)

    def count_timer_event(self) -> None:
        """Count one more timer start or stop event.

        Raises:
            InvalidInputError: When the file passes the timer event limit.
        """
        self._count("timer events", MAX_TIMER_EVENTS_PER_FILE)

    def count_exercise_title(self) -> None:
        """Count one more exercise title.

        Raises:
            InvalidInputError: When the file passes the exercise title limit.
        """
        self._count("exercise titles", MAX_EXERCISE_TITLES_PER_FILE)

    def count_split_summary(self) -> None:
        """Count one more split summary.

        Raises:
            InvalidInputError: When the file passes the split summary limit.
        """
        self._count("split summaries", MAX_SPLIT_SUMMARIES_PER_FILE)

    def count_field_description(self) -> None:
        """Count one more developer field description.

        Raises:
            InvalidInputError: When the file passes the field description limit.
        """
        self._count("field descriptions", MAX_FIELD_DESCRIPTIONS_PER_FILE)

    def check_depth(self, depth: int) -> None:
        """Refuse an XML element nested too deep.

        Args:
            depth: The number of elements open, the new one included.

        Raises:
            InvalidInputError: When the depth passes the nesting limit.
        """
        if depth > MAX_XML_DEPTH:
            raise core_exceptions.InvalidInputError(f"The file nests elements more than {MAX_XML_DEPTH} levels deep")


class SamplesBuilder:
    """Appends samples row by row and builds the aligned :class:`Samples` columns in time order.

    A decoder appends rows in the order the file writes them; :meth:`build` reorders them by time when the file wrote
    them out of order, keeping the file order of equal times.
    """

    def __init__(self, limits: FileLimits) -> None:
        """Start an empty table counted against the file's limits.

        Args:
            limits: The file's limits, shared by every builder of the file.
        """
        self._limits = limits
        self._in_order = True
        self._time: list[datetime] = []
        self._lat: list[float | None] = []
        self._lon: list[float | None] = []
        self._altitude: list[float | None] = []
        self._distance: list[float | None] = []
        self._speed: list[float | None] = []
        self._heart_rate: list[int | None] = []
        self._cadence: list[float | None] = []
        self._power: list[int | None] = []
        self._temperature: list[float | None] = []

    def append(
        self,
        time: datetime,
        *,
        lat: float | None = None,
        lon: float | None = None,
        altitude: float | None = None,
        distance: float | None = None,
        speed: float | None = None,
        heart_rate: int | None = None,
        cadence: float | None = None,
        power: int | None = None,
        temperature: float | None = None,
    ) -> None:
        """Append one sample; a channel left out is ``None`` for this row.

        Args:
            time: When the sample was recorded, timezone-aware UTC.
            lat: Latitude in degrees.
            lon: Longitude in degrees.
            altitude: Altitude in metres.
            distance: Cumulative distance in metres.
            speed: Speed in metres per second.
            heart_rate: Heart rate in beats per minute.
            cadence: Cadence in the device's native unit.
            power: Power in watts.
            temperature: Temperature in degrees Celsius.

        Raises:
            InvalidInputError: When the file passes the sample limit.
        """
        self._limits.count_sample()
        if self._time and time < self._time[-1]:
            self._in_order = False
        self._time.append(time)
        self._lat.append(lat)
        self._lon.append(lon)
        self._altitude.append(altitude)
        self._distance.append(distance)
        self._speed.append(speed)
        self._heart_rate.append(heart_rate)
        self._cadence.append(cadence)
        self._power.append(power)
        self._temperature.append(temperature)

    def __len__(self) -> int:
        """Return the number of rows appended so far.

        Returns:
            The row count.
        """
        return len(self._time)

    def build(self) -> Samples:
        """Return the rows appended so far, in time order.

        Returns:
            The sample table.
        """
        order = range(len(self._time)) if self._in_order else sorted(range(len(self._time)), key=self._time.__getitem__)
        return Samples(
            time=tuple(self._time[row] for row in order),
            lat=tuple(self._lat[row] for row in order),
            lon=tuple(self._lon[row] for row in order),
            altitude=tuple(self._altitude[row] for row in order),
            distance=tuple(self._distance[row] for row in order),
            speed=tuple(self._speed[row] for row in order),
            heart_rate=tuple(self._heart_rate[row] for row in order),
            cadence=tuple(self._cadence[row] for row in order),
            power=tuple(self._power[row] for row in order),
            temperature=tuple(self._temperature[row] for row in order),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Pause:
    """A stretch inside a session where the device was not timing, from when it stopped to when it resumed.

    Attributes:
        start: When timing stopped, UTC.
        end: When timing resumed, UTC.
    """

    start: datetime
    end: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class Lap:
    """A lap the device recorded, with the summary the file gives for it.

    Attributes:
        start_time: When the lap started, UTC.
        start_position_lat: Start latitude in degrees.
        start_position_long: Start longitude in degrees.
        end_position_lat: End latitude in degrees.
        end_position_long: End longitude in degrees.
        total_elapsed_time: Elapsed seconds.
        total_timer_time: Timed seconds.
        total_distance: Distance in metres.
        total_cycles: Cycles (strides, strokes or revolutions).
        total_calories: Calories in kcal.
        avg_heart_rate: Average heart rate in beats per minute.
        max_heart_rate: Maximum heart rate in beats per minute.
        avg_cadence: Average cadence in the device's native unit, whole part.
        max_cadence: Maximum cadence in the device's native unit, whole part.
        avg_fractional_cadence: The fractional part of the average cadence.
        max_fractional_cadence: The fractional part of the maximum cadence.
        avg_power: Average power in watts.
        max_power: Maximum power in watts.
        normalized_power: Normalized power in watts.
        total_work: Work in joules.
        total_ascent: Ascent in metres.
        total_descent: Descent in metres.
        avg_speed: Average speed in metres per second.
        max_speed: Maximum speed in metres per second.
        min_altitude: Lowest altitude in metres.
        max_altitude: Highest altitude in metres.
        intensity: The lap's intensity as the file names it (``active``, ``rest`` and so on).
        lap_trigger: What ended the lap as the file names it (``manual``, ``distance`` and so on).
        sport: The lap's sport as the file names it.
        sub_sport: The lap's sub sport as the file names it.
        avg_vertical_oscillation: Average vertical oscillation in millimetres.
        avg_stance_time: Average ground contact time in milliseconds.
        avg_vertical_ratio: Average vertical ratio in percent.
        avg_step_length: Average step length in millimetres.
        wkt_step_index: The ``message_index`` of the workout step the device recorded the lap in.
    """

    start_time: datetime
    start_position_lat: float | None = None
    start_position_long: float | None = None
    end_position_lat: float | None = None
    end_position_long: float | None = None
    total_elapsed_time: float | None = None
    total_timer_time: float | None = None
    total_distance: float | None = None
    total_cycles: int | None = None
    total_calories: int | None = None
    avg_heart_rate: int | None = None
    max_heart_rate: int | None = None
    avg_cadence: int | None = None
    max_cadence: int | None = None
    avg_fractional_cadence: float | None = None
    max_fractional_cadence: float | None = None
    avg_power: int | None = None
    max_power: int | None = None
    normalized_power: int | None = None
    total_work: int | None = None
    total_ascent: int | None = None
    total_descent: int | None = None
    avg_speed: float | None = None
    max_speed: float | None = None
    min_altitude: float | None = None
    max_altitude: float | None = None
    intensity: str | None = None
    lap_trigger: str | None = None
    sport: str | None = None
    sub_sport: str | None = None
    avg_vertical_oscillation: float | None = None
    avg_stance_time: float | None = None
    avg_vertical_ratio: float | None = None
    avg_step_length: float | None = None
    wkt_step_index: int | None = None

    def __post_init__(self) -> None:
        """Drop each value that is not a plausible number for its field."""
        _drop_implausible(self, _LAP_RANGES)


_LAP_RANGES = {
    "start_position_lat": _LATITUDE,
    "start_position_long": _LONGITUDE,
    "end_position_lat": _LATITUDE,
    "end_position_long": _LONGITUDE,
    "total_elapsed_time": _TIME,
    "total_timer_time": _TIME,
    "total_distance": _DISTANCE,
    "total_cycles": _WHOLE,
    "total_calories": _WHOLE,
    "avg_heart_rate": _HEART_RATE,
    "max_heart_rate": _HEART_RATE,
    "avg_cadence": _CADENCE,
    "max_cadence": _CADENCE,
    "avg_fractional_cadence": _FRACTION,
    "max_fractional_cadence": _FRACTION,
    "avg_power": _POWER,
    "max_power": _POWER,
    "normalized_power": _POWER,
    "total_work": _WHOLE,
    "total_ascent": _DISTANCE,
    "total_descent": _DISTANCE,
    "avg_speed": _SPEED,
    "max_speed": _SPEED,
    "min_altitude": _ALTITUDE,
    "max_altitude": _ALTITUDE,
    "avg_vertical_oscillation": _WHOLE,
    "avg_stance_time": _WHOLE,
    "avg_vertical_ratio": _WHOLE,
    "avg_step_length": _WHOLE,
    "wkt_step_index": _WHOLE,
}


@dataclass(frozen=True, slots=True, kw_only=True)
class Length:
    """One pool length of a lap-swimming session.

    Attributes:
        message_index: The length's index in the file.
        start_time: When the length started, UTC.
        total_elapsed_time: Elapsed seconds.
        total_timer_time: Timed seconds, ``None`` when the file gives none.
        total_strokes: Strokes.
        avg_speed: Average speed in metres per second.
        swim_stroke: The stroke as the file names it.
        avg_swimming_cadence: Average cadence in strokes per minute.
        length_type: ``active`` for a swum length, ``idle`` for rest.
    """

    message_index: int | None = None
    start_time: datetime | None = None
    total_elapsed_time: float | None = None
    total_timer_time: float | None = None
    total_strokes: int | None = None
    avg_speed: float | None = None
    swim_stroke: str | None = None
    avg_swimming_cadence: int | None = None
    length_type: str | None = None

    def __post_init__(self) -> None:
        """Drop each value that is not a plausible number for its field."""
        _drop_implausible(self, _LENGTH_RANGES)


_LENGTH_RANGES = {
    "message_index": _WHOLE,
    "total_elapsed_time": _TIME,
    "total_timer_time": _TIME,
    "total_strokes": _WHOLE,
    "avg_speed": _SPEED,
    "avg_swimming_cadence": _CADENCE,
}


@dataclass(frozen=True, slots=True, kw_only=True)
class SplitSummary:
    """A FIT split summary: the working time of one kind of split.

    Attributes:
        split_type: The split type as the file names it (``interval_active``, ``interval_rest`` and so on).
        total_timer_time: Working seconds, ``None`` when the file gives none.
    """

    split_type: str | None = None
    total_timer_time: float | None = None

    def __post_init__(self) -> None:
        """Drop a working time that is not a plausible number."""
        _drop_implausible(self, {"total_timer_time": _TIME})


@dataclass(frozen=True, slots=True, kw_only=True)
class DeviceSummary:
    """The totals the device itself reported for a session, each ``None`` when the file gives none.

    Attributes:
        total_elapsed_time: Elapsed seconds.
        total_timer_time: Timed seconds.
        distance: Distance in metres.
        calories: Calories in kcal.
        avg_heart_rate: Average heart rate in beats per minute.
        max_heart_rate: Maximum heart rate in beats per minute.
        avg_cadence: Average cadence in the device's native unit, whole part.
        max_cadence: Maximum cadence in the device's native unit, whole part.
        avg_fractional_cadence: The fractional part of the average cadence.
        max_fractional_cadence: The fractional part of the maximum cadence.
        avg_power: Average power in watts.
        max_power: Maximum power in watts.
        normalized_power: Normalized power in watts.
        avg_speed: Average speed in metres per second.
        max_speed: Maximum speed in metres per second.
        total_ascent: Ascent in metres.
        total_descent: Descent in metres.
        total_cycles: Cycles (strides, strokes or revolutions).
        pool_length: Length of the pool in metres.
        pool_length_unit: The unit the pool is measured in, as the file names it.
        workout_feeling: The athlete's feeling rating.
        workout_rpe: The athlete's perceived exertion.
        start_lat: Start latitude in degrees.
        start_lon: Start longitude in degrees.
    """

    total_elapsed_time: float | None = None
    total_timer_time: float | None = None
    distance: float | None = None
    calories: int | None = None
    avg_heart_rate: int | None = None
    max_heart_rate: int | None = None
    avg_cadence: int | None = None
    max_cadence: int | None = None
    avg_fractional_cadence: float | None = None
    max_fractional_cadence: float | None = None
    avg_power: int | None = None
    max_power: int | None = None
    normalized_power: int | None = None
    avg_speed: float | None = None
    max_speed: float | None = None
    total_ascent: int | None = None
    total_descent: int | None = None
    total_cycles: int | None = None
    pool_length: float | None = None
    pool_length_unit: str | None = None
    workout_feeling: int | None = None
    workout_rpe: int | None = None
    start_lat: float | None = None
    start_lon: float | None = None

    def __post_init__(self) -> None:
        """Drop each value that is not a plausible number for its field."""
        _drop_implausible(self, _SUMMARY_RANGES)


_SUMMARY_RANGES = {
    "total_elapsed_time": _TIME,
    "total_timer_time": _TIME,
    "distance": _DISTANCE,
    "calories": _WHOLE,
    "avg_heart_rate": _HEART_RATE,
    "max_heart_rate": _HEART_RATE,
    "avg_cadence": _CADENCE,
    "max_cadence": _CADENCE,
    "avg_fractional_cadence": _FRACTION,
    "max_fractional_cadence": _FRACTION,
    "avg_power": _POWER,
    "max_power": _POWER,
    "normalized_power": _POWER,
    "avg_speed": _SPEED,
    "max_speed": _SPEED,
    "total_ascent": _DISTANCE,
    "total_descent": _DISTANCE,
    "total_cycles": _WHOLE,
    "pool_length": _DISTANCE,
    "workout_feeling": _RATING,
    "workout_rpe": _RATING,
    "start_lat": _LATITUDE,
    "start_lon": _LONGITUDE,
}


@dataclass(frozen=True, slots=True, kw_only=True)
class Session:
    """One activity's worth of a file: a FIT session, a TCX ``Activity`` or a GPX file's tracks.

    Attributes:
        sport: The sport as a name ``activity_constants.define_activity_type`` resolves; ``None`` when the file names
            none.
        start_time: When the session started, UTC.
        samples: The session's samples, cut to its time range.
        pauses: Where the device stopped timing, in time order.
        laps: The laps the device recorded, in time order; empty when the file records none.
        lengths: The session's pool lengths.
        split_summaries: The session's FIT split summaries.
        sets: The session's FIT workout sets, each the row ``activity_sets`` stores.
        climbs: The climbs of the session.
        workout_steps: The planned workout steps the session followed.
        summary: The totals the device reported for the session.
        laps_add_up: Whether the laps describe the session wholly, so that a total the session does not report may be
            read as theirs. A file's laps do; the laps inside a stretch cut out of a recording do not, as the stretch
            begins and ends inside a lap the file still holds whole.
    """

    sport: str | None
    start_time: datetime
    samples: Samples
    pauses: tuple[Pause, ...] = ()
    laps: tuple[Lap, ...] = ()
    lengths: tuple[Length, ...] = ()
    split_summaries: tuple[SplitSummary, ...] = ()
    sets: tuple[list[object], ...] = ()
    climbs: tuple[activity_climbs_contracts.ActivityClimbsCreate, ...] = ()
    workout_steps: tuple[activity_workout_steps_contracts.ActivityWorkoutStepsCreate, ...] = ()
    summary: DeviceSummary = field(default_factory=DeviceSummary)
    laps_add_up: bool = True


@dataclass(frozen=True, slots=True, kw_only=True)
class Recording:
    """Everything one activity file holds, as it holds it.

    Attributes:
        format: The file format the recording was decoded from.
        sessions: The file's sessions, in time order.
        name: The activity name the file gives, ``None`` when it gives none.
        description: The activity description the file gives.
        manufacturer: The device manufacturer as the file names it.
        product: The device product as the file names it.
        local_time_offset: Seconds from UTC to the device's local time, as the FIT ``activity`` message gives it
            (``local_timestamp - timestamp``).
        device_time_offset: Seconds from UTC to the device's local time, as the FIT ``device_settings`` message gives
            it.
        multisport: Whether the device recorded the file as one multisport activity (the FIT ``activity`` message
            type is ``auto_multi_sport``); its sessions are the legs.
        timer_time: Timed seconds of the whole file as the FIT ``activity`` message gives it, ``None`` when it gives
            none.
        heart_rate_source: The heart-rate sensors the FIT ``device_info`` messages name, ``None`` when none names one.
    """

    format: FileFormat
    sessions: tuple[Session, ...]
    name: str | None = None
    description: str | None = None
    manufacturer: str | None = None
    product: str | None = None
    local_time_offset: int | None = None
    device_time_offset: int | None = None
    multisport: bool = False
    timer_time: float | None = None
    heart_rate_source: activity_constants.HeartRateSource | None = None


def samples_between(samples: Samples, start: datetime, end: datetime | None, *, end_inclusive: bool = False) -> Samples:
    """Return the rows recorded from ``start`` (inclusive) to ``end``.

    ``end`` is exclusive by default, so a sample on the instant one session ends and the next starts belongs to the
    later one only; ``end_inclusive`` keeps a sample on ``end`` itself, for a range that ends where nothing follows.

    Args:
        samples: The table to cut.
        start: The first instant to keep.
        end: Where the range ends; ``None`` keeps everything from ``start`` on.
        end_inclusive: Whether a sample at ``end`` belongs to the range.

    Returns:
        The rows in the range.
    """
    first = bisect.bisect_left(samples.time, start)
    if end is None:
        last = len(samples)
    elif end_inclusive:
        last = bisect.bisect_right(samples.time, end)
    else:
        last = bisect.bisect_left(samples.time, end)
    return samples.rows(first, last)


def split_at_pauses(times: Sequence[datetime], pauses: Sequence[Pause]) -> list[range]:
    """Split sample times into runs of recording, a new run starting at the first time at or after a pause's end.

    Args:
        times: Sample times in time order.
        pauses: The pauses.

    Returns:
        The index range of each run into ``times``, each non-empty, in order; one run when no pause falls between the
        times, none when there are no times.
    """
    ends = sorted(pause.end for pause in pauses)
    runs: list[range] = []
    first = 0
    passed = 0
    for index, time in enumerate(times):
        resumed = False
        while passed < len(ends) and ends[passed] <= time:
            passed += 1
            resumed = True
        if resumed and index > first:
            runs.append(range(first, index))
            first = index
    if times:
        runs.append(range(first, len(times)))
    return runs
