"""Public operations for activity files: parse a file, analyse a stored activity, and write one as a file."""

import uuid
import warnings
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import IO

from pydantic import TypeAdapter

import core.exceptions as core_exceptions
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_file_import.assembly as activity_file_import_assembly
import modules.activities.activity_file_import.constants as activity_file_import_constants
import modules.activities.activity_file_import.contracts as activity_file_import_contracts
import modules.activities.activity_file_import.fit_decoder as activity_file_import_fit_decoder
import modules.activities.activity_file_import.gpx_encoder as activity_file_import_gpx_encoder
import modules.activities.activity_file_import.parser_registry as activity_file_import_parser_registry
import modules.activities.activity_file_import.recording as activity_file_import_recording
import modules.activities.activity_file_import.stored_recording as activity_file_import_stored_recording
import modules.activities.activity_file_import.tcx_encoder as activity_file_import_tcx_encoder
import modules.activities.activity_file_import.trim as activity_file_import_trim

#: The shape of the assembly's parsed laps component, which a caller of :func:`analyse_stored_activity` reads.
_LAPS_COMPONENT: TypeAdapter[list[dict[str, object]]] = TypeAdapter(list[dict[str, object]])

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


def _analysable_session(
    session: activity_file_import_contracts.StoredSession, window: tuple[int, int] | None
) -> activity_file_import_recording.Session:
    """Return a stored session as one the analysis can read, cut to a stretch of its recording.

    The stored session is built as an encoder wants it, and an encoder has no use for the distance the samples counted,
    which is what the analysis reads first, so it is put back. The window is then cut out of it: the stretch's totals
    are left to the samples that are kept, and so is every lap's, since a lap the stretch cuts into no longer describes
    what it did. Cutting nothing is what clearing a window analyses, and the same happens to it — the values stored on
    the activity are those of the stretch being undone, so they cannot be taken as the whole recording's.

    Args:
        session: The stored activity, its samples and its laps, unmasked.
        window: The first and last offset to keep, in milliseconds from the recording's start; ``None`` for a session
            holding every sample.

    Returns:
        The session, holding the kept stretch of the recording.

    Raises:
        InvalidInputError: When the activity has no samples, or the window keeps none of them.
        ProcessingError: When the activity has no start, which only a masked read lacks.
    """
    activity = session.activity
    if activity.start_time is None:
        raise core_exceptions.ProcessingError("The activity has no start to measure its samples from")
    start = activity.start_time
    stored = activity_file_import_stored_recording.recording_from_stored(
        activity, [session], "fit", keep_distance=True
    ).sessions[0]
    if not stored.samples:
        raise core_exceptions.InvalidInputError("The activity has no samples to analyse")
    trimmed = activity_file_import_trim.trim_session(
        stored,
        None if window is None else start + timedelta(milliseconds=window[0]),
        None if window is None else start + timedelta(milliseconds=window[1]),
    )
    if trimmed is None:
        raise core_exceptions.InvalidInputError("The trim window keeps no sample of the activity")
    return trimmed


def analyse_stored_activity(
    session: activity_file_import_contracts.StoredSession,
    window: tuple[int, int] | None,
    default_timezone: str,
    lap_distance_km: float,
) -> activity_file_import_contracts.RecomputedSession:
    """Run today's analysis over a stored session, or over a stretch cut out of its recording.

    The activity's values are those of the analysed stretch, and so are the lap rows: a lap the stretch cuts into keeps
    its start and has every other value computed from the samples inside it. A session without a window is analysed the
    same way, from every sample rather than from what its row holds, which is what putting a trim right does. The
    samples the analysis read are not returned: the caller already has them, since it is the session's own.

    Args:
        session: The stored activity, every one of its samples and its laps in recorded order, unmasked.
        window: The first and last sample offset to analyse, in milliseconds from the recording's start; ``None`` to
            analyse every sample.
        default_timezone: The owner's IANA timezone, used when the activity names none.
        lap_distance_km: Distance after which a lap is generated, for an activity whose file recorded none.

    Returns:
        The activity as the analysis computed it, with the lap rows it produced.

    Raises:
        InvalidInputError: When the session has no samples to analyse, or the window keeps none.
        ProcessingError: When the activity has no owner, which an analysis needs as the owner of what it computes.
    """
    user_id = session.activity.user_id
    if user_id is None:
        raise core_exceptions.ProcessingError("The activity has no owner to analyse it for")
    parsed = activity_file_import_assembly.assemble(
        activity_file_import_recording.Recording(
            format="fit",
            sessions=(_analysable_session(session, window),),
            name=session.activity.name,
            description=session.activity.description,
        ),
        user_id,
        session.activity.name,
        default_timezone,
        lap_distance_km,
    ).activities[0]
    return activity_file_import_contracts.RecomputedSession(
        activity=parsed.activity, laps=_LAPS_COMPONENT.validate_python(parsed.components["laps"])
    )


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
