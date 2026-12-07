"""Public parser-registry operations for activity files."""

import uuid
import warnings
from dataclasses import dataclass

import core.exceptions as core_exceptions
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_file_import.fit_decoder as activity_file_import_fit_decoder
import modules.activities.activity_file_import.parser_registry as activity_file_import_parser_registry

#: Kilometres in a mile, the length of an imperial athlete's automatic lap.
_KM_PER_MILE = 1.609344

#: The length in kilometres of a metric athlete's automatic lap.
_DEFAULT_LAP_DISTANCE_KM = 1.0

#: How many distinct warning messages a parse reports; a hostile file can raise one for every few bytes it holds.
MAX_REPORTED_WARNINGS = 20


@dataclass(frozen=True, slots=True)
class ParseReport:
    """A parsed file and the warnings its parser raised reading past defects in it.

    Attributes:
        parsed: The parsed file.
        warnings: The first :data:`MAX_REPORTED_WARNINGS` distinct warning messages, in the order they were raised.
        warning_count: How many distinct warning messages the parse raised, those past the first included.
    """

    parsed: activity_contracts.ParsedFile
    warnings: tuple[str, ...]
    warning_count: int


def parse_reporting_warnings(
    file_extension: str,
    path: str,
    user_id: uuid.UUID,
    activity_name: str | None,
    default_timezone: str,
    lap_distance_km: float,
) -> ParseReport:
    """Parse a file with the parser registered for its extension, returning the warnings it raised.

    The target of an isolated parse: module-level and pure, with picklable arguments and result. A child process
    has no log handlers, so a warning it printed would reach stderr with nothing to say which file raised it. It
    changes the process-wide warning state, which only a process that runs one parse at a time may do, as an
    isolated child does.

    Args:
        file_extension: The file extension, including the dot.
        path: Path of the file to parse.
        user_id: ID of the user the file belongs to.
        activity_name: Optional activity name override.
        default_timezone: Timezone to assume when the file carries none.
        lap_distance_km: Distance of an automatic lap, for a session with no device laps.

    Returns:
        The parsed file and its warnings.

    Raises:
        UnsupportedFormatError: When no parser is registered for the extension.
    """
    parser = activity_file_import_parser_registry.get_parser(file_extension)
    if parser is None:
        supported = ", ".join(activity_file_import_parser_registry.supported_extensions())
        raise core_exceptions.UnsupportedFormatError(
            f"File extension not supported. Supported file extensions are {supported}"
        )
    # ``default`` records a warning once per message and place, so one the parser repeats is held once; distinct
    # ones are bounded by the parse's memory limit.
    with warnings.catch_warnings(record=True, action="default") as raised:
        parsed = parser(path, user_id, activity_name, default_timezone, lap_distance_km)
    messages = tuple(dict.fromkeys(str(warning.message) for warning in raised))
    return ParseReport(parsed, messages[:MAX_REPORTED_WARNINGS], len(messages))


def auto_lap_distance_km(imperial: bool) -> float:
    """Return the distance of an automatic lap in the athlete's units.

    Args:
        imperial: Whether the athlete uses imperial units.

    Returns:
        One mile in km for imperial athletes, 1 km otherwise.
    """
    return _KM_PER_MILE if imperial else _DEFAULT_LAP_DISTANCE_KM


def exercise_catalogue() -> activity_file_import_fit_decoder.FitExerciseCatalogue:
    """Return the FIT profile's exercise catalogue, which names an exercise category or exercise code.

    Returns:
        The immutable catalogue.
    """
    return activity_file_import_fit_decoder.get_exercise_catalogue()
