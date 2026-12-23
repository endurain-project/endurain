"""Public operations for activity files: parse a file, and write a stored activity as one."""

import uuid
import warnings
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import IO

import core.exceptions as core_exceptions
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_file_import.constants as activity_file_import_constants
import modules.activities.activity_file_import.contracts as activity_file_import_contracts
import modules.activities.activity_file_import.fit_decoder as activity_file_import_fit_decoder
import modules.activities.activity_file_import.gpx_encoder as activity_file_import_gpx_encoder
import modules.activities.activity_file_import.parser_registry as activity_file_import_parser_registry
import modules.activities.activity_file_import.recording as activity_file_import_recording
import modules.activities.activity_file_import.stored_recording as activity_file_import_stored_recording
import modules.activities.activity_file_import.tcx_encoder as activity_file_import_tcx_encoder

#: Kilometres in a mile, the length of an imperial athlete's automatic lap.
_KM_PER_MILE = 1.609344

#: The length in kilometres of a metric athlete's automatic lap.
_DEFAULT_LAP_DISTANCE_KM = 1.0

#: How many distinct warning messages a parse reports; a hostile file can raise one for every few bytes it holds.
MAX_REPORTED_WARNINGS = 20

#: How much of the start of a file :func:`is_fit_without_activity` needs.
FILE_HEAD_BYTES = 1024

type _Encoder = Callable[[activity_file_import_recording.Recording, IO[bytes]], None]

#: The recording format and the encoder of each format a stored activity is written as.
_ENCODERS: dict[
    activity_file_import_constants.ExportFormat, tuple[activity_file_import_recording.FileFormat, _Encoder]
] = {
    activity_file_import_constants.ExportFormat.GPX: ("gpx", activity_file_import_gpx_encoder.encode_gpx),
    activity_file_import_constants.ExportFormat.TCX: ("tcx", activity_file_import_tcx_encoder.encode_tcx),
}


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


def is_fit_without_activity(file_name: str, head: bytes) -> bool:
    """Say whether a file is a FIT file of another kind than an activity, from its first bytes.

    A watch also writes FIT files of its daily monitoring, sleep, courses and more. Only a file that says it is one of
    those counts: one that is damaged, or does not say what it is, is left for the parser to judge.

    Args:
        file_name: The file's name; ``.fit``, or ``.fit.gz`` for a compressed one.
        head: The first :data:`FILE_HEAD_BYTES` of the file, or all of a shorter one.

    Returns:
        True when the file says it holds something else than an activity.
    """
    name = file_name.lower()
    if name.endswith(".fit.gz"):
        try:
            head = zlib.decompressobj(wbits=zlib.MAX_WBITS | 16).decompress(head, FILE_HEAD_BYTES)
        except zlib.error:
            return False
    elif not name.endswith(".fit"):
        return False
    return activity_file_import_fit_decoder.read_file_type(head) not in (None, "activity")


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


def encode_stored_activity(
    export_format: activity_file_import_constants.ExportFormat,
    activity: activity_schema.ActivityRead,
    sessions: Sequence[activity_file_import_contracts.StoredSession],
    target: IO[bytes],
) -> None:
    """Write a stored activity as a file.

    Args:
        export_format: The file format.
        activity: The activity, unmasked, which names and describes the file.
        sessions: Its sessions in time order: the activity itself with its samples and laps, or each leg of a
            multisport one.
        target: The binary stream the file is written to, a sample at a time.

    Raises:
        InvalidInputError: When the format is GPX and no sample has a position, since a GPX track holds positioned
            points only.
    """
    file_format, encode = _ENCODERS[export_format]
    encode(activity_file_import_stored_recording.recording_from_stored(activity, sessions, file_format), target)
