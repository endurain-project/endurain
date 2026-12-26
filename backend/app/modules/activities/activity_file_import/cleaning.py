"""Cleans a decoded session's samples of what a device or an app wrote wrongly, before anything is computed from them.

The decoders keep what the file says; this module drops what no athlete could have done, so every later stage (streams,
distance, speeds, elevation) works from trustworthy samples. It is pure: a session goes in, a cleaned session comes out.

The rules, applied in this order to each session's sample table:

* A session whose samples span longer than a session may last is refused.
* A heart rate of 0 is a dropout of the strap, not a heart that stopped: the row loses it. Cadence 0 and power 0 are
  real (coasting, standing still) and stay.
* A heart rate, cadence or temperature outside the range the file formats hold (and every encoder writes), a power
  above what a rider can produce, and a distance or altitude outside what a session can reach, is a corrupt or
  crafted value, not a reading: the row loses it.
* Rows with the same time become one row; per channel the first value in file order that is not ``None`` wins, so a
  dropout or corrupt value never hides the real reading it shares a time with, and the position is taken as a pair,
  from the first row that has both coordinates.
* A position of exactly (0, 0), "null island", is a GPS that has no fix: the row loses its position, not its other
  channels.
* A negative speed or one above the sport's cap is not recorded speed: the device speed of that row is dropped, and so
  is a position that implies a speed above the cap from the last kept position, which is how a one-sample GPS jump is
  removed while the track goes on from the point before it. A step is judged over at least one second, so the wander
  of a high-rate recording is not a speed. The first position is only provisional: a watch's first fix can be where it
  last saw the sky, so when the step away from it is too fast but the track that follows (past any glitches) is
  not, the first fix is kept, and when the track is not reachable from it, the first fix is the one dropped. A device
  ``distance`` within range is never changed.
"""

import dataclasses

from geopy.distance import great_circle

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_file_import.recording as activity_file_import_recording
import modules.activities.activity_file_import.xml_values as activity_file_import_xml_values

#: The fastest speed in metres per second a sport bucket can plausibly record. A paddled boat reaches about 6.3 m/s
#: (a rowing eight or a K4) and more on a current; a sail or a wave is held only to the cap of every other sport.
_FOOT_MAX_SPEED = 12.0
_BIKE_MAX_SPEED = 35.0
_SWIM_MAX_SPEED = 6.0
_PADDLE_MAX_SPEED = 10.0
_OTHER_MAX_SPEED = activity_file_import_recording.MAX_SPEED

#: The temperature range in degrees Celsius a sensor can plausibly record, from polar winter to a car in the sun.
_MIN_TEMPERATURE = -100.0
_MAX_TEMPERATURE = 100.0

_FOOT_SPORTS = ("run", "walk", "hike")
_PADDLE_SPORTS = ("rowing", "kayaking", "stand_up_paddling")
_WATER_SPORTS = ("swim", "rowing", "kayaking", "stand_up_paddling", "surf", "windsurf", "kitesurf", "sailing")


def is_water_sport(sport: str | None) -> bool:
    """Return whether a session's sport is done on water (swimming, rowing, paddling, sailing and the like).

    Args:
        sport: The session's sport name, ``None`` when the file names none.

    Returns:
        True for a sport done on water.
    """
    if not sport:
        return False
    activity_type = activity_constants.define_activity_type(sport)
    return any(activity_type in activity_constants.ACTIVITY_TYPES_BY_SPORT[name] for name in _WATER_SPORTS)


#: The fewest consecutive agreeing fixes that make a stretch of the track rather than a glitch.
_MIN_TRACK_FIXES = 3

#: The shortest time in seconds a step between two fixes counts for when its speed is judged. A GPS wanders by a metre
#: or so, which is no speed over a second but looks like one over the 0.05 s between the fixes of a 20 Hz recording; a
#: jump of a kilometre is still far above any cap over a second.
_MIN_STEP_SECONDS = 1.0


def _max_speed(sport: str | None) -> float:
    """Return the speed cap of a session's sport.

    Args:
        sport: The session's sport name, ``None`` when the file names none.

    Returns:
        The cap in metres per second.
    """
    if not sport:
        return _OTHER_MAX_SPEED
    activity_type = activity_constants.define_activity_type(sport)
    by_sport = activity_constants.ACTIVITY_TYPES_BY_SPORT
    if any(activity_type in by_sport[name] for name in _FOOT_SPORTS):
        return _FOOT_MAX_SPEED
    if activity_type in by_sport["bike"]:
        return _BIKE_MAX_SPEED
    if activity_type in by_sport["swim"]:
        return _SWIM_MAX_SPEED
    if any(activity_type in by_sport[name] for name in _PADDLE_SPORTS):
        return _PADDLE_MAX_SPEED
    return _OTHER_MAX_SPEED


def _within[T: (int, float)](values: tuple[T | None, ...], low: float, high: float) -> list[T | None]:
    """Drop the values outside a range.

    Args:
        values: One channel's column.
        low: The lowest value kept.
        high: The highest value kept.

    Returns:
        The column with every value outside ``low`` to ``high`` as ``None``; NaN is outside every range.
    """
    return [value if value is not None and low <= value <= high else None for value in values]


def _first_known[T](values: list[T | None], rows: list[int]) -> T | None:
    """Return the first value among the given rows that is not ``None``.

    Args:
        values: One channel's column.
        rows: The row indexes to look at, in file order.

    Returns:
        The first value that is not ``None``, ``None`` when there is none.
    """
    for row in rows:
        if values[row] is not None:
            return values[row]
    return None


def _merge_duplicate_times(samples: activity_file_import_recording.Samples) -> activity_file_import_recording.Samples:
    """Merge rows that share a time into one row, the first known value of each channel winning.

    Args:
        samples: The table, in time order.

    Returns:
        The table with one row per time.
    """
    groups: list[list[int]] = []
    for row, time in enumerate(samples.time):
        if groups and samples.time[groups[-1][0]] == time:
            groups[-1].append(row)
        else:
            groups.append([row])
    if len(groups) == len(samples):
        return samples
    columns = {
        field.name: tuple(_first_known(column, group) for group in groups)
        for field in dataclasses.fields(samples)
        if field.name not in ("time", "lat", "lon")
        for column in (getattr(samples, field.name),)
    }
    positions = [
        next(
            (
                (samples.lat[row], samples.lon[row])
                for row in group
                if samples.lat[row] is not None and samples.lon[row] is not None
            ),
            (None, None),
        )
        for group in groups
    ]
    return activity_file_import_recording.Samples(
        time=tuple(samples.time[group[0]] for group in groups),
        lat=tuple(lat for lat, _ in positions),
        lon=tuple(lon for _, lon in positions),
        **columns,
    )


def _drop_unreadings(samples: activity_file_import_recording.Samples) -> activity_file_import_recording.Samples:
    """Drop the distances, altitudes, heart rates, cadences, powers and temperatures that are not readings.

    Args:
        samples: The table.

    Returns:
        The table with every value of those channels outside its range as ``None``, a heart rate of 0 included.
    """
    return dataclasses.replace(
        samples,
        distance=tuple(_within(samples.distance, 0, activity_file_import_recording.MAX_DISTANCE)),
        altitude=tuple(
            _within(
                samples.altitude,
                activity_file_import_xml_values.MIN_ALTITUDE,
                activity_file_import_xml_values.MAX_ALTITUDE,
            )
        ),
        heart_rate=tuple(
            _within(
                samples.heart_rate,
                activity_file_import_xml_values.MIN_HEART_RATE,
                activity_file_import_xml_values.MAX_HEART_RATE,
            )
        ),
        cadence=tuple(_within(samples.cadence, 0, activity_file_import_xml_values.MAX_CADENCE)),
        power=tuple(_within(samples.power, 0, activity_file_import_recording.MAX_POWER)),
        temperature=tuple(_within(samples.temperature, _MIN_TEMPERATURE, _MAX_TEMPERATURE)),
    )


def clean_session(session: activity_file_import_recording.Session) -> activity_file_import_recording.Session:
    """Return the session with its samples cleaned.

    Args:
        session: The decoded session.

    Returns:
        The session with distances, altitudes, heart rates, cadences, powers and temperatures outside their range and
        speeds outside zero to the sport's cap removed, duplicate times merged and null-island positions cleared;
        everything else is as it was.

    Raises:
        InvalidInputError: When the session's samples span longer than
            :data:`~recording.MAX_SESSION_SECONDS`.
    """
    times = session.samples.time
    if times and (times[-1] - times[0]).total_seconds() > activity_file_import_recording.MAX_SESSION_SECONDS:
        raise core_exceptions.InvalidInputError(
            f"The file holds a session longer than {activity_file_import_recording.MAX_SESSION_SECONDS // 86_400} days"
        )
    samples = _merge_duplicate_times(_drop_unreadings(session.samples))
    cap = _max_speed(session.sport)
    lat = list(samples.lat)
    lon = list(samples.lon)
    speed = _within(samples.speed, 0, cap)

    for row in range(len(samples)):
        if lat[row] == 0.0 and lon[row] == 0.0:
            lat[row] = lon[row] = None
    positioned = [row for row in range(len(samples)) if lat[row] is not None and lon[row] is not None]

    def metres_between(first: int, second: int) -> float:
        """Return the great-circle distance between two positioned rows."""
        return great_circle((lat[first], lon[first]), (lat[second], lon[second])).meters

    def too_fast(first: int, second: int) -> bool:
        """Return whether going from one positioned row to a later one is faster than the sport's cap."""
        seconds = max((samples.time[second] - samples.time[first]).total_seconds(), _MIN_STEP_SECONDS)
        return metres_between(first, second) / seconds > cap

    # Consecutive positioned fixes that agree with one another (no step above the cap) form a run. A short run that
    # does not agree with the track around it is a glitch; a long one, or a run the track returns from, is not.
    runs: list[list[int]] = []
    for row in positioned:
        if runs and not too_fast(runs[-1][-1], row):
            runs[-1].append(row)
        else:
            runs.append([row])
    # The first run of at least the track's fewest fixes after each run, in one pass from the end.
    track_after: list[int | None] = [None] * len(runs)
    for index in range(len(runs) - 2, -1, -1):
        track_after[index] = index + 1 if len(runs[index + 1]) >= _MIN_TRACK_FIXES else track_after[index + 1]
    anchor: int | None = None
    for index, run in enumerate(runs):
        if anchor is None:
            # The first fixes can be where the device last saw the sky; the track that follows agrees with itself. A
            # short first run the track is reachable from, past the glitches between them, is the track's start.
            track = track_after[index]
            keep = len(run) >= _MIN_TRACK_FIXES or track is None or not too_fast(run[-1], runs[track][0])
        elif not too_fast(anchor, run[0]):
            keep = True
        else:
            # The track returns from a glitch: what follows is back by the anchor, not on from this run. Reachable
            # alone does not say so, as after a few minutes nearly any fix is.
            following = runs[index + 1][0] if index + 1 < len(runs) else None
            returns = (
                following is not None
                and not too_fast(anchor, following)
                and metres_between(anchor, following) < metres_between(run[-1], following)
            )
            keep = len(run) >= _MIN_TRACK_FIXES and not returns
        if keep:
            anchor = run[-1]
        else:
            for row in run:
                lat[row] = lon[row] = None

    cleaned = dataclasses.replace(
        samples,
        lat=tuple(lat),
        lon=tuple(lon),
        speed=tuple(speed),
    )
    return dataclasses.replace(session, samples=cleaned)
