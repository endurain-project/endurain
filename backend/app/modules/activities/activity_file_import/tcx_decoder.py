"""Decode a TCX file into a :class:`~modules.activities.activity_file_import.recording.Recording`.

The decoder streams the file with ``defusedxml`` and matches elements by local name, so any namespace prefix works.
Each ``Activity`` is one session. It keeps what the file says and does no math: a value the file leaves out or writes
as an unusable number is ``None``.
"""

from datetime import datetime, timedelta
from xml.etree.ElementTree import Element

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError, iterparse

import core.exceptions as core_exceptions
import modules.activities.activity_file_import.recording as activity_file_import_recording
import modules.activities.activity_file_import.xml_values as activity_file_import_xml_values

_ROOT = "TrainingCenterDatabase"
_NO_TIME_MESSAGE = "Invalid TCX file - no activity start or end time found"

_Path = tuple[str, ...]

#: How long before its first trackpoint an activity may say it started; any further off it is not the recording's start.
_MAX_START_LEAD = timedelta(seconds=60)

#: The values of a ``Lap`` or ``Trackpoint``, by the path of local names below it; ``None`` is an element without text.
_Values = dict[_Path, str | None]

#: The elements a ``Trackpoint`` is read from, by path. Only the first element of each path is kept, and one inside
#: another element of its own path is kept only when that element is the first too.
_POINT_PATHS = frozenset(
    {
        ("Time",),
        ("Position",),
        ("Position", "LatitudeDegrees"),
        ("Position", "LongitudeDegrees"),
        ("AltitudeMeters",),
        ("DistanceMeters",),
        ("HeartRateBpm",),
        ("HeartRateBpm", "Value"),
        ("Cadence",),
        ("Extensions",),
        ("Extensions", "TPX"),
        ("Extensions", "TPX", "RunCadence"),
        ("Extensions", "TPX", "Speed"),
        ("Extensions", "TPX", "Watts"),
    }
)

#: The elements a ``Lap`` is read from, by path.
_LAP_PATHS = frozenset(
    {
        ("TotalTimeSeconds",),
        ("DistanceMeters",),
        ("MaximumSpeed",),
        ("Calories",),
        ("AverageHeartRateBpm",),
        ("AverageHeartRateBpm", "Value"),
        ("MaximumHeartRateBpm",),
        ("MaximumHeartRateBpm", "Value"),
        ("Intensity",),
        ("TriggerMethod",),
        ("Cadence",),
        ("Extensions",),
        ("Extensions", "LX"),
        ("Extensions", "LX", "AvgRunCadence"),
        ("Extensions", "LX", "MaxRunCadence"),
        ("Extensions", "LX", "MaxBikeCadence"),
        ("Extensions", "LX", "AvgSpeed"),
        ("Extensions", "LX", "AvgWatts"),
        ("Extensions", "LX", "MaxWatts"),
        ("Extensions", "LX", "Steps"),
    }
)

_PATHS_OF = {"Lap": _LAP_PATHS, "Trackpoint": _POINT_PATHS}


class _Owner:
    """The values of the ``Lap`` or ``Trackpoint`` being read, collected as its fields open and close."""

    def __init__(self, name: str) -> None:
        """Start an empty owner.

        Args:
            name: ``Lap`` or ``Trackpoint``.
        """
        self.paths = _PATHS_OF[name]
        self.values: _Values = {}

    def open(self, parent: _Path | None, name: str) -> _Path | None:
        """Claim a child element when it is the first of its path.

        Args:
            parent: The path of the parent element, ``None`` when the parent is not kept.
            name: The child's local name.

        Returns:
            The child's path, or ``None`` when it is not read or an element of its path came first.
        """
        if parent is None:
            return None
        path = (*parent, name)
        if path not in self.paths or path in self.values:
            return None
        self.values[path] = None
        return path


def _number(text: str | None) -> float | None:
    """Read text as a finite number.

    Args:
        text: The text, or ``None``.

    Returns:
        The number, or ``None`` when absent, not a number or not finite.
    """
    return activity_file_import_xml_values.finite_number(text)


def _integer(text: str | None) -> int | None:
    """Read text as a whole number.

    Args:
        text: The text, or ``None``.

    Returns:
        The number rounded to a whole number, or ``None`` when it is not a finite number.
    """
    value = _number(text)
    return None if value is None else round(value)


def _lowered(text: str | None) -> str | None:
    """Read text in lower case.

    Args:
        text: The text, or ``None``.

    Returns:
        The text, or ``None`` when absent or blank.
    """
    if text is None or not text.strip():
        return None
    return text.strip().lower()


def _read_lap(
    start_time: str | None, values: _Values, samples_have_cadence: bool
) -> activity_file_import_recording.Lap | None:
    """Read a ``Lap``.

    The schema defines the lap's ``Cadence`` as its average, but Garmin Connect writes the lap's highest cadence
    there. When the lap's own trackpoints carry cadence, the lap's cadence is left to them; ``Cadence`` is read as the
    schema's average only for a lap whose trackpoints carry none.

    Args:
        start_time: The lap's ``StartTime`` attribute.
        values: The lap's field values.
        samples_have_cadence: Whether a trackpoint of the lap carries cadence.

    Returns:
        The lap, or ``None`` when its ``StartTime`` is missing or unparseable.
    """
    start = activity_file_import_xml_values.utc_time(start_time)
    if start is None:
        return None
    lx = ("Extensions", "LX")
    avg_cadence = _integer(values.get((*lx, "AvgRunCadence")))
    if avg_cadence is None and not samples_have_cadence:
        avg_cadence = _integer(values.get(("Cadence",)))
    max_cadence = _integer(values.get((*lx, "MaxRunCadence")))
    if max_cadence is None:
        max_cadence = _integer(values.get((*lx, "MaxBikeCadence")))
    return activity_file_import_recording.Lap(
        start_time=start,
        total_timer_time=_number(values.get(("TotalTimeSeconds",))),
        total_distance=_number(values.get(("DistanceMeters",))),
        max_speed=_number(values.get(("MaximumSpeed",))),
        total_calories=_integer(values.get(("Calories",))),
        avg_heart_rate=_integer(values.get(("AverageHeartRateBpm", "Value"))),
        max_heart_rate=_integer(values.get(("MaximumHeartRateBpm", "Value"))),
        intensity=_lowered(values.get(("Intensity",))),
        lap_trigger=_lowered(values.get(("TriggerMethod",))),
        avg_cadence=avg_cadence,
        max_cadence=max_cadence,
        avg_speed=_number(values.get((*lx, "AvgSpeed"))),
        avg_power=_integer(values.get((*lx, "AvgWatts"))),
        max_power=_integer(values.get((*lx, "MaxWatts"))),
        total_cycles=_integer(values.get((*lx, "Steps"))),
    )


class _ActivityReader:
    """Collects one ``Activity``: its trackpoints, laps, track boundaries and id time."""

    def __init__(self, sport: str | None, limits: activity_file_import_recording.FileLimits) -> None:
        """Start an empty activity.

        Args:
            sport: The ``Sport`` attribute.
            limits: The file's limits.
        """
        self.sport = sport.strip() if sport and sport.strip() else None
        self._limits = limits
        self.id_time: datetime | None = None
        self._builder = activity_file_import_recording.SamplesBuilder(limits)
        self._laps: list[activity_file_import_recording.Lap] = []
        self._pauses: list[activity_file_import_recording.Pause] = []
        self._track_start: datetime | None = None
        self._track_end: datetime | None = None
        self._previous_end: datetime | None = None
        self._lap_has_cadence = False
        self._lap_has_track = False

    def start_lap(self) -> None:
        """Begin a ``Lap``."""
        self._lap_has_cadence = False
        self._lap_has_track = False

    def start_track(self) -> None:
        """Begin a ``Track``."""
        self._track_start = None
        self._track_end = None

    def end_track(self) -> None:
        """End a ``Track``; a gap since the previous track of the same lap is a pause.

        A lap's first track starts a new lap, not a resumed recording, so the gap before it is no pause.
        """
        start, end = self._track_start, self._track_end
        if start is None or end is None:
            return
        previous = self._previous_end
        if self._lap_has_track and previous is not None and start > previous:
            self._pauses.append(activity_file_import_recording.Pause(start=previous, end=start))
        self._lap_has_track = True
        if previous is None or end > previous:
            self._previous_end = end

    def add_lap(self, start_time: str | None, values: _Values) -> None:
        """Add a ``Lap``'s summary.

        Args:
            start_time: The lap's ``StartTime`` attribute.
            values: The lap's field values.
        """
        lap = _read_lap(start_time, values, self._lap_has_cadence)
        if lap is not None:
            self._limits.count_lap()
            self._laps.append(lap)

    def add_trackpoint(self, values: _Values) -> None:
        """Add a ``Trackpoint`` as a sample; one without a parseable time is skipped.

        Args:
            values: The trackpoint's field values.

        Raises:
            InvalidInputError: When the file passes the sample limit.
        """
        time = activity_file_import_xml_values.utc_time(values.get(("Time",)))
        if time is None:
            return
        lat, lon = activity_file_import_xml_values.position(
            values.get(("Position", "LatitudeDegrees")), values.get(("Position", "LongitudeDegrees"))
        )
        tpx = ("Extensions", "TPX")
        # A Cadence element without a number (empty, or not a number) leaves the running cadence read.
        cadence_value = _number(values.get(("Cadence",)))
        if cadence_value is None:
            cadence_value = _number(values.get((*tpx, "RunCadence")))
        cadence = activity_file_import_xml_values.non_negative(cadence_value)
        if cadence is not None:
            self._lap_has_cadence = True
        self._builder.append(
            time,
            lat=lat,
            lon=lon,
            altitude=activity_file_import_xml_values.altitude(values.get(("AltitudeMeters",))),
            distance=_number(values.get(("DistanceMeters",))),
            speed=activity_file_import_xml_values.non_negative(_number(values.get((*tpx, "Speed")))),
            heart_rate=activity_file_import_xml_values.whole(_number(values.get(("HeartRateBpm", "Value")))),
            cadence=cadence,
            power=activity_file_import_xml_values.whole(_number(values.get((*tpx, "Watts")))),
        )
        if self._track_start is None or time < self._track_start:
            self._track_start = time
        if self._track_end is None or time > self._track_end:
            self._track_end = time

    def build(self) -> activity_file_import_recording.Session | None:
        """Return the activity as a session.

        Returns:
            The session, or ``None`` when no trackpoint has a time. It starts at the ``Id`` time (without one the first
            lap's) when that leads into the first trackpoint, else at the first trackpoint.
        """
        if len(self._builder) == 0:
            return None
        samples = self._builder.build()
        start = self.id_time or (self._laps[0].start_time if self._laps else None)
        if start is None or not timedelta(0) <= samples.time[0] - start <= _MAX_START_LEAD:
            start = samples.time[0]
        calories = [lap.total_calories for lap in self._laps if lap.total_calories is not None]
        return activity_file_import_recording.Session(
            sport=self.sport,
            start_time=start,
            samples=samples,
            pauses=tuple(self._pauses),
            laps=tuple(self._laps),
            summary=activity_file_import_recording.DeviceSummary(calories=sum(calories) if calories else None),
        )


def _text(element: Element) -> str | None:
    """Return an element's text, ``None`` when blank.

    Args:
        element: The element.

    Returns:
        The stripped text, or ``None``.
    """
    return element.text.strip() if element.text and element.text.strip() else None


def decode_tcx(path: str) -> activity_file_import_recording.Recording:
    """Read a TCX file into a recording, one session per ``Activity``.

    Args:
        path: The TCX file.

    Returns:
        The recording.

    Raises:
        InvalidInputError: When the file is not well-formed TCX, holds no usable activity, or passes a file or nesting
            limit.
        ProcessingError: When the file cannot be read.
    """
    limits = activity_file_import_recording.FileLimits()
    sessions: list[activity_file_import_recording.Session] = []
    description: str | None = None
    stack: list[Element] = []
    owners: list[_Owner] = []
    paths: list[_Path | None] = []
    activity: _ActivityReader | None = None
    try:
        with open(path, "rb") as source:
            for event, element in iterparse(source, events=("start", "end"), forbid_dtd=True):
                name = activity_file_import_xml_values.local_name(element.tag)
                if event == "start":
                    if not stack and name != _ROOT:
                        raise core_exceptions.InvalidInputError("Invalid TCX file - not a TrainingCenterDatabase")
                    stack.append(element)
                    limits.check_depth(len(stack))
                    if name in _PATHS_OF:
                        owners.append(_Owner(name))
                        paths.append(())
                    else:
                        paths.append(owners[-1].open(paths[-1], name) if owners and paths else None)
                    if name == "Activity":
                        limits.count_session()
                        activity = _ActivityReader(element.get("Sport"), limits)
                    elif name == "Lap" and activity is not None:
                        activity.start_lap()
                    elif name == "Track" and activity is not None:
                        activity.start_track()
                    continue
                stack.pop()
                field_path = paths.pop()
                owner = owners.pop() if name in _PATHS_OF else None
                if owners and field_path:
                    owners[-1].values[field_path] = element.text
                parent = stack[-1] if stack else None
                parent_name = activity_file_import_xml_values.local_name(parent.tag) if parent is not None else ""
                if activity is not None:
                    if name == "Trackpoint":
                        activity.add_trackpoint(owner.values if owner else {})
                    elif name == "Track":
                        activity.end_track()
                    elif name == "Lap":
                        activity.add_lap(element.get("StartTime"), owner.values if owner else {})
                    elif name == "Id" and parent_name == "Activity":
                        activity.id_time = activity_file_import_xml_values.utc_time(element.text)
                    elif name == "Notes" and parent_name == "Activity" and description is None:
                        description = _text(element)
                    elif name == "Activity":
                        if (session := activity.build()) is not None:
                            sessions.append(session)
                        activity = None
                if parent is not None:
                    element.clear()
                    parent.remove(element)
    except (ParseError, DefusedXmlException, LookupError) as err:
        # LookupError: the XML declaration names an encoding Python does not know.
        raise core_exceptions.InvalidInputError("Can't open TCX file") from err
    except OSError as err:
        raise core_exceptions.ProcessingError("Can't open TCX file") from err
    if not sessions:
        raise core_exceptions.InvalidInputError(_NO_TIME_MESSAGE)
    return activity_file_import_recording.Recording(
        format="tcx",
        sessions=tuple(sessions),
        description=description,
    )
