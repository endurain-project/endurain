"""Public parser-registry operations for activity files."""

import uuid

import core.exceptions as core_exceptions
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_file_import.fit_decoder as activity_file_import_fit_decoder
import modules.activities.activity_file_import.parser_registry as activity_file_import_parser_registry

#: Kilometres in a mile, the length of an imperial athlete's automatic lap.
_KM_PER_MILE = 1.609344

#: The length in kilometres of a metric athlete's automatic lap.
_DEFAULT_LAP_DISTANCE_KM = 1.0


def parse(
    file_extension: str,
    path: str,
    user_id: uuid.UUID,
    activity_name: str | None,
    default_timezone: str,
    lap_distance_km: float,
) -> activity_contracts.ParsedFile:
    """Parse a file with the parser registered for its extension.

    Module-level and pure, with picklable arguments and result, so a caller can run it in an isolated process.

    Args:
        file_extension: The file extension, including the dot.
        path: Path of the file to parse.
        user_id: ID of the user the file belongs to.
        activity_name: Optional activity name override.
        default_timezone: Timezone to assume when the file carries none.
        lap_distance_km: Distance of an automatic lap, for a session with no device laps.

    Returns:
        The parsed file.

    Raises:
        UnsupportedFormatError: When no parser is registered for the extension.
    """
    parser = activity_file_import_parser_registry.get_parser(file_extension)
    if parser is None:
        supported = ", ".join(activity_file_import_parser_registry.supported_extensions())
        raise core_exceptions.UnsupportedFormatError(
            f"File extension not supported. Supported file extensions are {supported}"
        )
    return parser(path, user_id, activity_name, default_timezone, lap_distance_km)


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
