"""The Strava-export specialisation of the bulk-import source, and its archive layout.

A Strava export is a folder of activity files plus an ``activities.csv`` manifest
and a ``media`` directory. Three things follow from that, and all three are facts
about Strava rather than about bulk import:

* the manifest supplies names, descriptions and gear the exported files omit,
* it lists a multi-activity ``.fit`` once per activity inside it, so importing
  every activity from every listing multiplies them (a 5-activity file becomes
  25),
* the photos ship next to the files rather than inside them.

Activities knows nothing about Strava: this module registers a
:class:`BulkImportFormat` that says where the activity files are, where the user
drops them, and how to build the source that answers those three questions. It
also hands bulk import the export's gear import, which runs before the source is
built.
"""

import csv
import math
import os
import re
import tempfile
import uuid
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from pydantic import TypeAdapter, ValidationError
from sqlalchemy.orm import Session

import core.config as core_config
import core.database as core_database
import core.exceptions as core_exceptions
import core.file_uploads as file_uploads
import core.localized_datetime as core_localized_datetime
import core.logger as core_logger
import core.text_imports as core_text_imports
import core.timezone as core_timezone
import core.types as core_types
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.activities.activity_media.integration_service as activity_media_integration
import modules.gears.gear.integration_service as gears_integration
import modules.strava.constants as strava_constants
import modules.strava.gear_service as strava_gear_service

logger = core_logger.get_logger(__name__)

_ACTIVITIES_FOLDER = "activities"

#: What reading one photo out of the export raises: one too large, and the damaged, unsupported or encrypted members.
#: Reading touches no database or storage, so none of these is an outage.
_UNREADABLE_PHOTO_ERRORS = (
    core_exceptions.PayloadTooLargeError,
    *activity_ingestion_integration.UNREADABLE_MEMBER_ERRORS,
)

#: Longest activity name the activities table stores.
_MAX_NAME_LENGTH = 250

#: The rule every name a client sends for an activity follows.
_DISPLAY_NAME = TypeAdapter(core_types.DisplayName)


#: The folder of an export holding the activity photos.
MEDIA_FOLDER = "media"

#: How ``activities.csv`` writes an activity's start, e.g. ``Oct 21, 2023, 8:13:28 AM``.
_STRAVA_CSV_DATE_FORMAT = "%b %d, %Y, %I:%M:%S %p"


@dataclass(frozen=True, slots=True)
class StravaManifestRow:
    """One ``activities.csv`` row, with the columns the import uses.

    The numbers are the export's SI copies (the second ``Elapsed Time``, ``Distance`` and ``Max Heart Rate``
    columns), never the display copies that carry thousands separators. A number the row leaves empty, refuses or
    has no column for is ``None``.

    Attributes:
        strava_activity_id: The Strava activity id, or ``None`` when the row has none or an invalid one.
        activity_date: The ``Activity Date`` as written.
        start: ``activity_date`` as an aware UTC instant, or ``None`` when it cannot be read.
        name: The activity name, cut or emptied as :func:`_fit_name` says.
        activity_type: The ``Activity Type`` as written, such as ``Virtual Ride``.
        description: The activity description.
        private_note: The athlete's private note.
        gear: The ``Activity Gear`` as written.
        filename: The base name of the activity file, empty for an activity recorded without one.
        media: The names of the photos this row owns.
        elapsed_time: Elapsed time in seconds.
        moving_time: Moving time in seconds.
        distance: Distance in metres.
        max_hr: Maximum heart rate in beats per minute.
        average_hr: Average heart rate in beats per minute.
        average_speed: Average speed in metres per second.
        max_speed: Maximum speed in metres per second.
        elevation_gain: Elevation gain in metres.
        elevation_loss: Elevation loss in metres.
        perceived_exertion: Perceived exertion on Strava's 1 to 10 scale, or ``None`` when the row has none or one
            outside that scale.
    """

    strava_activity_id: int | None
    activity_date: str
    start: datetime | None
    name: str
    activity_type: str
    description: str
    private_note: str
    gear: str
    filename: str
    media: tuple[str, ...]
    elapsed_time: float | None
    moving_time: float | None
    distance: float | None
    max_hr: float | None
    average_hr: float | None
    average_speed: float | None
    max_speed: float | None
    elevation_gain: float | None
    elevation_loss: float | None
    perceived_exertion: float | None


@dataclass(frozen=True, slots=True)
class StravaActivitiesManifest:
    """The rows of a parsed ``activities.csv``.

    Attributes:
        by_filename: The rows with a file, by the file's base name; a list because a file can be listed twice.
        by_date: The rows with a file and a readable start, by that start.
        without_file: The rows of activities recorded without a file.
    """

    by_filename: dict[str, list[StravaManifestRow]]
    by_date: dict[datetime, list[StravaManifestRow]]
    without_file: list[StravaManifestRow]

    def row_for(self, file_base_name: str) -> StravaManifestRow | None:
        """Return the row that lists a file, the last when several do.

        Args:
            file_base_name: The base name of the activity file.

        Returns:
            The row, or ``None`` when the manifest does not list the file.
        """
        rows = self.by_filename.get(file_base_name)
        return rows[-1] if rows else None


@dataclass(slots=True)
class _ManifestTally:
    """What a manifest parse left out, for the one warning each kind gets.

    Attributes:
        ignored_ids: Activity ids that are not valid.
        refused_numbers: Numbers that are not plain non-negative decimals.
        shared_media: Photos left out because an earlier row owns them.
        surplus_media: Photos left out beyond the cap of a row.
        repeated_files: Rows that list a file an earlier row lists.
        ignored_exertions: Perceived exertions outside Strava's 1 to 10 scale.
    """

    ignored_ids: int = 0
    refused_numbers: int = 0
    shared_media: int = 0
    surplus_media: int = 0
    repeated_files: int = 0
    ignored_exertions: int = 0


_STRAVA_ACTIVITIES_HEADERS = {
    "Filename",
    "Activity Description",
    "Activity Gear",
    "Activity ID",
    "Media",
    "Activity Date",
    "Activity Name",
    "Activity Type",
}

#: Where an export has the columns the import uses. Strava translates the headers to the athlete's language and keeps
#: the order, so an export in another language is read by position. ``Media`` is not here: it is the last column of
#: exports with more or fewer columns before it.
_COLUMN_POSITIONS: dict[str, tuple[int, ...]] = {
    "Activity ID": (0,),
    "Activity Date": (1,),
    "Activity Name": (2,),
    "Activity Type": (3,),
    "Activity Description": (4,),
    "Elapsed Time": (5, 15),
    "Distance": (6, 17),
    "Max Heart Rate": (7, 30),
    "Activity Private Note": (10,),
    "Activity Gear": (11,),
    "Filename": (12,),
    "Moving Time": (16,),
    "Max Speed": (18,),
    "Average Speed": (19,),
    "Elevation Gain": (20,),
    "Elevation Loss": (21,),
    "Average Heart Rate": (31,),
    "Perceived Exertion": (43,),
}

#: The columns whose header a later column repeats (the elapsed time, distance, maximum heart rate, relative effort and
#: commute), whatever the language. A column added or dropped before the last of them moves a pair apart.
_REPEATED_COLUMNS = ((5, 15), (6, 17), (7, 30), (8, 37), (9, 50))

#: Strava's scale of perceived exertion, and the factor to Endurain's 10 to 100 ``workout_rpe``.
_MIN_EXERTION = 1
_MAX_EXERTION = 10
_EXERTION_FACTOR = 10

#: The most activities whose type is read to tell what a sport is.
_SPORT_SAMPLE = 200

#: What an entry id of a row without a file starts with; the rest is the row's Strava activity id.
_FILELESS_ENTRY_PREFIX = "manifest:"

#: The most characters the description and the private notes of an activity hold.
_MAX_TEXT_LENGTH = 2500

#: A number as the export writes the SI columns: digits, a fraction and an exponent, no sign or separator.
_PLAIN_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")


def parse_activities_manifest(manifest_path: str) -> StravaActivitiesManifest | None:
    """Parses a Strava ``activities.csv`` manifest.

    Args:
        manifest_path: Path of the manifest file.

    Returns:
        The manifest's rows, or ``None`` when the file cannot be parsed.

    Raises:
        UnknownExportLayoutError: When the file lacks the required headers and is not an export in another language.
    """
    strava_activities_file_name = os.path.basename(manifest_path)
    try:
        by_filename: dict[str, list[StravaManifestRow]] = {}
        by_date: dict[datetime, list[StravaManifestRow]] = {}
        without_file: list[StravaManifestRow] = []
        tally = _ManifestTally()
        listed_media: set[str] = set()
        rows: list[StravaManifestRow] = []
        for csv_row in core_text_imports.read_bounded_csv(manifest_path):
            rows.append(_manifest_row(_with_english_headers(csv_row), tally, listed_media))
        for row in _with_translated_starts(rows):
            if not row.filename:
                without_file.append(row)
                continue
            if row.filename in by_filename:
                tally.repeated_files += 1
            by_filename.setdefault(row.filename, []).append(row)
            if row.start is not None:
                by_date.setdefault(row.start, []).append(row)
        _log_tally(tally, strava_activities_file_name)
        logger.info(
            "Strava bulk import: activities.csv parsed",
            extra=core_logger.context(console=True, row_count=len(rows), without_file=len(without_file)),
        )
        return StravaActivitiesManifest(by_filename, by_date, without_file)
    except core_exceptions.UnknownExportLayoutError:
        logger.warning(
            "Aborting Strava bulk activities import: the columns are not those of a Strava export",
            extra=core_logger.context(console=True, file_name=strava_activities_file_name),
        )
        raise
    except (
        core_exceptions.PayloadTooLargeError,
        core_exceptions.InvalidInputError,
        csv.Error,
        UnicodeDecodeError,
    ) as err:
        # An oversized, malformed, ragged or non-text manifest is the user's file, not a server failure.
        logger.warning(
            "Strava activities CSV parsing aborted",
            extra=core_logger.context(console=True, file_name=strava_activities_file_name, detail=str(err)),
        )
        return None
    except core_exceptions.DomainError as err:
        # ``read_bounded_csv`` raises 424 when the file cannot be stat'd or opened.
        logger.error(
            "Strava activities CSV parsing aborted", extra=core_logger.context(console=True, detail=err.detail)
        )
        return None


def _with_english_headers(csv_row: core_text_imports.CsvRow) -> core_text_imports.CsvRow:
    """Return a manifest line whose columns the import can read by their English header.

    Args:
        csv_row: The line, of an export in any language.

    Returns:
        The line itself when it has the headers the import needs, otherwise one that names its columns by position.

    Raises:
        UnknownExportLayoutError: When the headers are not English and either the columns that repeat are not where an
            export has them, or the line does not hold an activity id, a file and photos where it should.
    """
    if set(csv_row.headers) >= _STRAVA_ACTIVITIES_HEADERS:
        return csv_row
    repeated = [set(positions) for positions in csv_row.columns.values() if len(positions) > 1]
    if not all(any(positions >= set(pair) for positions in repeated) for pair in _REPEATED_COLUMNS):
        raise core_exceptions.UnknownExportLayoutError("The columns of activities.csv are not those of a Strava export")
    named = core_text_imports.CsvRow({**_COLUMN_POSITIONS, "Media": (len(csv_row.values) - 1,)}, csv_row.values)
    if (
        not named["Activity ID"].strip().isdecimal()
        or not _is_inside(_ACTIVITIES_FOLDER, named["Filename"])
        or not all(_is_inside(MEDIA_FOLDER, photo) for photo in named["Media"].split("|"))
    ):
        raise core_exceptions.UnknownExportLayoutError("A row of activities.csv is not laid out as Strava's are")
    return named


def _is_inside(folder: str, listed: str) -> bool:
    """Return whether a file the manifest lists is in a folder of the export; an empty cell lists none."""
    return not listed.strip() or listed.strip().startswith(f"{folder}/")


def _log_tally(tally: _ManifestTally, file_name: str) -> None:
    """Log what a manifest parse left out, one warning per kind and counts only.

    Args:
        tally: The counts of the parse.
        file_name: The manifest's file name.
    """
    if tally.ignored_ids:
        logger.warning(
            "Strava bulk import: invalid Strava activity ids ignored",
            extra=core_logger.context(console=True, file_name=file_name, ignored=tally.ignored_ids),
        )
    if tally.refused_numbers:
        logger.warning(
            "Strava bulk import: numbers in activities.csv that are not plain non-negative decimals were ignored",
            extra=core_logger.context(console=True, file_name=file_name, refused=tally.refused_numbers),
        )
    if tally.ignored_exertions:
        logger.warning(
            "Strava bulk import: perceived exertions outside the scale of 1 to 10 in activities.csv were ignored",
            extra=core_logger.context(console=True, file_name=file_name, ignored=tally.ignored_exertions),
        )
    if tally.repeated_files:
        logger.warning(
            "Strava bulk import: activities.csv lists a file more than once",
            extra=core_logger.context(console=True, file_name=file_name, repeated=tally.repeated_files),
        )
    if tally.shared_media or tally.surplus_media:
        logger.warning(
            "Strava bulk import: photos listed by more than one activity or beyond the cap were left out",
            extra=core_logger.context(
                console=True, file_name=file_name, shared=tally.shared_media, skipped=tally.surplus_media
            ),
        )


def _manifest_row(
    csv_row: core_text_imports.CsvRow, tally: _ManifestTally, listed_media: set[str]
) -> StravaManifestRow:
    """Read the columns the import uses from one manifest line.

    Args:
        csv_row: The line.
        tally: Counts the values the row leaves out.
        listed_media: The photos earlier rows own; the photos this row keeps are added.

    Returns:
        The row.
    """
    # ``strips the path``: a listed path is cut to the file's name, as files are read from the archive's folder.
    filename = os.path.basename(csv_row["Filename"])
    id_text = csv_row["Activity ID"].strip()
    strava_activity_id = _strava_activity_id(id_text)
    if id_text and strava_activity_id is None:
        tally.ignored_ids += 1
    activity_date = csv_row["Activity Date"]
    media, shared, surplus = _own_media(csv_row["Media"], listed_media)
    tally.shared_media += shared
    tally.surplus_media += surplus
    # The export's second ``Max Heart Rate`` is the SI copy, filled on fewer rows than the display copy it repeats.
    max_hr_copy = 1 if (csv_row.get("Max Heart Rate", 1) or "").strip() else 0
    return StravaManifestRow(
        strava_activity_id=strava_activity_id,
        activity_date=activity_date,
        start=_parse_start(activity_date),
        name=_fit_name(csv_row["Activity Name"], filename),
        activity_type=csv_row["Activity Type"],
        description=csv_row["Activity Description"],
        private_note=csv_row.get("Activity Private Note") or "",
        gear=csv_row["Activity Gear"],
        filename=filename,
        media=media,
        elapsed_time=_number(csv_row, "Elapsed Time", tally, occurrence=1),
        moving_time=_number(csv_row, "Moving Time", tally),
        distance=_number(csv_row, "Distance", tally, occurrence=1),
        max_hr=_number(csv_row, "Max Heart Rate", tally, occurrence=max_hr_copy),
        average_hr=_number(csv_row, "Average Heart Rate", tally),
        average_speed=_number(csv_row, "Average Speed", tally),
        max_speed=_number(csv_row, "Max Speed", tally),
        elevation_gain=_number(csv_row, "Elevation Gain", tally),
        elevation_loss=_number(csv_row, "Elevation Loss", tally),
        perceived_exertion=_exertion(csv_row, tally),
    )


def _exertion(csv_row: core_text_imports.CsvRow, tally: _ManifestTally) -> float | None:
    """Read the perceived exertion of a manifest line, on Strava's scale of 1 to 10.

    Args:
        csv_row: The line.
        tally: Counts the numbers refused and the exertions outside the scale.

    Returns:
        The exertion, or ``None`` when the column is missing, empty or refused, or the value is outside the scale,
        which is counted.
    """
    exertion = _number(csv_row, "Perceived Exertion", tally)
    if exertion is not None and not _MIN_EXERTION <= exertion <= _MAX_EXERTION:
        tally.ignored_exertions += 1
        return None
    return exertion


def _number(
    csv_row: core_text_imports.CsvRow, name: str, tally: _ManifestTally, *, occurrence: int = 0
) -> float | None:
    """Read a number from one column of a manifest line.

    Args:
        csv_row: The line.
        name: The column's header.
        tally: Counts the numbers refused.
        occurrence: Which of the columns with that header to read, from 0.

    Returns:
        The number, or ``None`` when the column is missing or empty, or its value is not a plain finite
        non-negative decimal (nan, inf, a sign, a separator or text), which is counted.
    """
    text = (csv_row.get(name, occurrence) or "").strip()
    if not text:
        return None
    if _PLAIN_NUMBER.fullmatch(text):
        number = float(text)
        if math.isfinite(number):
            return number
    tally.refused_numbers += 1
    return None


def _parse_start(activity_date: str) -> datetime | None:
    """Read an ``Activity Date`` of an English export as an aware UTC instant.

    Args:
        activity_date: The date as the export writes it.

    Returns:
        The instant, or ``None`` when the date is not written the way an English export writes it.
    """
    try:
        return core_timezone.to_utc_aware(datetime.strptime(activity_date, _STRAVA_CSV_DATE_FORMAT))
    except ValueError:
        return None


def _with_translated_starts(rows: list[StravaManifestRow]) -> list[StravaManifestRow]:
    """Read the starts an export in another language than English writes in its own.

    Args:
        rows: Every row of the manifest.

    Returns:
        The rows, those with an unread start given the one their date says, if it can be read.
    """
    unread = list(dict.fromkeys(row.activity_date for row in rows if row.start is None and row.activity_date))
    starts = dict(
        zip(unread, core_localized_datetime.read_datetimes(unread, strava_constants.EXPORT_LANGUAGES), strict=True)
    )
    return [row if row.start else replace(row, start=starts.get(row.activity_date)) for row in rows] if starts else rows


def _own_media(media_string: str, listed_media: set[str]) -> tuple[tuple[str, ...], int, int]:
    """Keep the photos a manifest row may attach: each distinct one, not listed by an earlier row, up to the cap.

    A row can list the same photo or thousands of photos, and a photo several rows list would be read for each of
    them; the first row to list a photo owns it. A listed path is cut to its file name, as photos are read from the
    export's media folder only.

    Args:
        media_string: The row's pipe-separated ``Media`` value.
        listed_media: The photos earlier rows own; the photos this row keeps are added.

    Returns:
        The file names of the photos the row keeps, the number of its photos an earlier row owns and the number
        left out beyond the cap.
    """
    names = list(dict.fromkeys(name for item in media_string.split("|") if (name := os.path.basename(item.strip()))))
    own = [name for name in names if name not in listed_media]
    kept = own[: strava_constants.BULK_IMPORT_MAX_PHOTOS_PER_ACTIVITY]
    listed_media.update(kept)
    return tuple(kept), len(names) - len(own), len(own) - len(kept)


def create_gear_dictionary_for_bulk_import(user_id: uuid.UUID, db: Session) -> dict[str, list[uuid.UUID]]:
    """Creates a dictionary that links gear names in Endurain to their Endurain gear IDs.

    Each gear is found by its nickname and by the name Strava gives its shoes in activities.csv:
    "{brand} {model} {name}", or "{brand} {model}" for a shoe that had no name in shoes.csv. A key is a name with
    its whitespace collapsed and its case folded (:func:`~modules.strava.gear_service.name_key`); a key that two
    gear items answer to is left out, so an activity is never given gear it may not have.

    Args:
        user_id: The importing user.
        db: Database session.

    Returns:
        Dictionary that uses the gear key to look up the gear ID in a list of one; empty when the user has no
        gear, which only means no activity is linked to one.
    """
    claims: dict[str, set[uuid.UUID]] = {}
    for item in gears_integration.get_gear_user(user_id, db) or []:
        # A nameless shoe's nickname was made up on import; Strava writes only its brand and model.
        name = "" if strava_gear_service.is_unnamed_shoe(item) else item.nickname.strip()
        strava_name = " ".join(part for part in [(item.brand or "").strip(), (item.model or "").strip(), name] if part)
        for key in (strava_gear_service.name_key(item.nickname), strava_gear_service.name_key(strava_name)):
            if key:
                claims.setdefault(key, set()).add(item.id)
    ambiguous = [key for key, ids in claims.items() if len(ids) > 1]
    if ambiguous:
        logger.warning(
            "Strava bulk import: ambiguous gear names, answered to by more than one gear, are not matched",
            extra=core_logger.context(console=True, ambiguous=len(ambiguous)),
        )
    return {key: [next(iter(ids))] for key, ids in claims.items() if len(ids) == 1}


def build_metadata(
    file_base_name: str,
    strava_activities: StravaActivitiesManifest | None,
    gear_ids_by_key: dict[str, list[uuid.UUID]] | None = None,
) -> activity_ingestion_integration.BulkImportMetadata:
    """Creates the metadata a Strava activities file's ``activities.csv`` row gives its activity.

    Args:
        file_base_name: The base filename being processed, also the key into ``strava_activities``.
        strava_activities: The parsed ``activities.csv``.
        gear_ids_by_key: The user's gear ids by :func:`~modules.strava.gear_service.name_key`, to resolve the gear
            the CSV names.

    Returns:
        The metadata found for the activity; the default (nothing known) when the manifest does not list the file.
    """
    row = strava_activities.row_for(file_base_name) if strava_activities is not None else None
    if row is None:
        logger.debug(
            "Bulk file import: no data in activities.csv for activity",
            extra=core_logger.context(console=True, file_name=file_base_name),
        )
        return activity_ingestion_integration.BulkImportMetadata()
    return _row_metadata(row, gear_ids_by_key)


def _row_metadata(
    row: StravaManifestRow, gear_ids_by_key: dict[str, list[uuid.UUID]] | None
) -> activity_ingestion_integration.BulkImportMetadata:
    """Build the metadata one manifest row gives the activity it lists.

    Args:
        row: The row.
        gear_ids_by_key: The user's gear ids by :func:`~modules.strava.gear_service.name_key`, to resolve the gear
            the row names.

    Returns:
        The metadata of the row.
    """
    # Strava writes the gear as bikes.csv and shoes.csv name it, so it is matched by name, ignoring case and spacing.
    activity_gear = row.gear.strip()
    gear_ids = (gear_ids_by_key or {}).get(strava_gear_service.name_key(activity_gear)) if activity_gear else None
    if activity_gear and not gear_ids:
        logger.debug(
            "Bulk file import: gear named in activities.csv not found, not adding gear to activity",
            extra=core_logger.context(console=True, file_name=row.filename),
        )
    logger.debug(
        "Bulk file import: activities.csv metadata extracted",
        extra=core_logger.context(console=True, file_name=row.filename),
    )
    # The Strava activity id becomes a Strava source beside the file's: a file source keeps the activity from being
    # live Strava data. Media is attached after the activity exists.
    return activity_ingestion_integration.BulkImportMetadata(
        listed=True,
        name=row.name or None,
        description=row.description or None,
        private_notes=row.private_note or None,
        activity_type=strava_constants.activity_type_for_sport_name(row.activity_type),
        gear_ids=(gear_ids[0],) if gear_ids else (),
        workout_rpe=None if row.perceived_exertion is None else round(row.perceived_exertion * _EXERTION_FACTOR),
        strava_activity_id=None if row.strava_activity_id is None else str(row.strava_activity_id),
        match_start=row.start,
    )


def _fit_name(name: str, file_base_name: str) -> str:
    """Cut an activity name the activities table cannot hold, at a word boundary where there is one.

    A name that is blank, holds a text direction control or a NUL, which the table cannot store, is not applied, so
    the activity keeps the name of its file.

    Args:
        name: The name from the manifest row.
        file_base_name: The base filename being processed, named in the log of a cut or refused name.

    Returns:
        The name unchanged when it fits, otherwise at most 250 characters, stripped; an empty string when the name
        is empty or refused.
    """
    if not name:
        return name
    if len(name) > _MAX_NAME_LENGTH:
        head = name[:_MAX_NAME_LENGTH]
        # A cut that lands exactly before a space already ends on a word; otherwise drop the partial last word.
        cut = head if name[_MAX_NAME_LENGTH].isspace() else head.rpartition(" ")[0] or head
        logger.warning(
            "Bulk file import: activity name in activities.csv is too long, truncating it",
            extra=core_logger.context(console=True, file_name=file_base_name, length=len(name)),
        )
        name = cut.strip()
    reason: str | None = "nul_character" if "\x00" in name else None
    if reason is None:
        try:
            _DISPLAY_NAME.validate_python(name)
        except ValidationError as err:
            reason = err.errors()[0]["type"]
    if reason is not None:
        logger.warning(
            "Bulk file import: activity name in activities.csv is refused, keeping the file's own name",
            extra=core_logger.context(console=True, file_name=file_base_name, reason=reason),
        )
        return ""
    return name


def _strava_activity_id(activity_id_value: str) -> int | None:
    """Reads the Strava activity id an ``activities.csv`` row lists a file under.

    Args:
        activity_id_value: The row's ``Activity ID``, stripped.

    Returns:
        The id, or ``None`` when the row has none or it is not a whole number of up to 19 digits.
    """
    if not (
        activity_id_value.isascii()
        and activity_id_value.isdigit()
        and re.fullmatch(activity_contracts.PROVIDER_ACTIVITY_ID_PATTERN, str(int(activity_id_value)))
    ):
        return None
    return int(activity_id_value)


def import_media_from_strava_bulk_export(
    strava_activities: StravaActivitiesManifest,
    created_activity: activity_schema.ActivityRead,
    file_base_name: str,
    read_member: activity_ingestion_integration.ArchiveMemberReader,
    db: Session,
) -> None:
    """Import media files associated with a Strava bulk export activity.

    Reads the photo names that :func:`parse_activities_manifest` left on the row of the given
    file, then attaches each referenced image found in the export's ``media`` folder.

    Args:
        strava_activities: The parsed ``activities.csv``.
        created_activity: The newly created activity object to which media will
            be attached.
        file_base_name: Base filename of the activity file, used as the lookup key
            in strava_activities.
        read_member: Reads a member of the archive being imported by name.
        db: SQLAlchemy database session.
    """
    if created_activity.id is None:
        logger.warning(
            "Bulk file import: cannot import media, created activity has no id",
            extra=core_logger.context(console=True, file_name=file_base_name),
        )
        return
    row = strava_activities.row_for(file_base_name)
    if row is None:
        return
    import_row_media(row, created_activity.id, file_base_name, read_member, db)


def import_row_media(
    row: StravaManifestRow,
    activity_id: uuid.UUID,
    file_base_name: str,
    read_member: activity_ingestion_integration.ArchiveMemberReader,
    db: Session,
) -> None:
    """Attach the photos a manifest row owns to the activity it lists, reading each from the export's media folder.

    Args:
        row: The manifest row.
        activity_id: The activity to attach the photos to.
        file_base_name: The row's file or entry, named in the log.
        read_member: Reads a member of the archive being imported by name.
        db: SQLAlchemy database session.
    """
    if not row.media:
        logger.debug(
            "Bulk file import: no media list in activities.csv",
            extra=core_logger.context(console=True, file_name=file_base_name),
        )
        return
    for media_file_base_name in row.media:
        try:
            data = read_member(f"{MEDIA_FOLDER}/{media_file_base_name}", file_uploads.MAX_IMAGE_BYTES)
        except _UNREADABLE_PHOTO_ERRORS as err:
            logger.warning(
                "Bulk file import: media file cannot be read from the export, skipping it",
                extra=core_logger.context(console=True, file_name=media_file_base_name, error_type=type(err).__name__),
            )
            continue
        if data is None:
            logger.warning(
                "Bulk file import: media file is not in the export, skipping it",
                extra=core_logger.context(console=True, file_name=media_file_base_name),
            )
            continue
        create_activity_media_from_strava_bulk_import(activity_id, media_file_base_name, data, db)


def create_activity_media_from_strava_bulk_import(
    activity_id: uuid.UUID,
    media_strava_filename: str,
    data: bytes,
    db: Session,
) -> None:
    """Attaches a media file from a Strava export to an activity that was just imported.

    The bytes are validated as an image through the unified upload pipeline before
    they are stored and become servable; a rejected file is logged and skipped so
    one bad photo does not fail the activity. A database or storage failure is not the
    photo's, so it propagates to the caller.

    Args:
        activity_id: The imported activity.
        media_strava_filename: The file's name in the export.
        data: The file's bytes.
        db: Database session.
    """
    try:
        with tempfile.TemporaryDirectory(prefix="strava-media-") as work_dir:
            path = os.path.join(work_dir, "media")
            with open(path, "wb") as handle:
                handle.write(data)
            try:
                file_uploads.validate_local_file_sync(
                    path, kind=file_uploads.UploadKind.IMAGE, filename=media_strava_filename
                )
            except core_exceptions.DomainError as err:
                logger.warning(
                    "Bulk file import: rejecting media file that failed image validation",
                    extra=core_logger.context(console=True, file_name=media_strava_filename, detail=err.detail),
                )
                return

        # The media module owns the storage key and area; this only supplies the
        # validated bytes, which keeps the photo reachable on object storage and
        # only through the token-gated route.
        activity_media_integration.attach_media_bytes(activity_id, media_strava_filename, data, db)
        logger.debug(
            "Bulk file import: media file imported",
            extra=core_logger.context(console=True, file_name=media_strava_filename),
        )
    except core_exceptions.DomainError as err:
        logger.warning(
            "Bulk file import: rejecting media file the media module refused",
            extra=core_logger.context(console=True, file_name=media_strava_filename, detail=err.detail),
        )


def _refuse_unstorable_row(row: StravaManifestRow) -> None:
    """Refuse a row without a file whose values an activity cannot hold, with the bounds a manual entry has.

    The elapsed time is at most one week, as the time of a manual entry; the moving time is within it; the whole
    numbers (distance, elevation, heart rate) fit the integer columns; the times, speeds and the pace (the inverse of
    the average speed) fit the decimal columns. A value beyond them is a row the athlete did not mean, and storing it
    would fail as a database error or break the date arithmetic.

    Args:
        row: The manifest row, with a start, an elapsed time and a distance.

    Raises:
        InvalidInputError: When a value is beyond what an activity holds.
    """
    if row.elapsed_time is None or row.elapsed_time > activity_constants.EFFORT_LOOKBACK.total_seconds():
        raise core_exceptions.InvalidInputError("The elapsed time of the activity is longer than a week")
    if row.moving_time is not None and row.moving_time > row.elapsed_time:
        raise core_exceptions.InvalidInputError("The moving time of the activity is longer than its elapsed time")
    whole_numbers = (row.distance, row.elevation_gain, row.elevation_loss, row.average_hr, row.max_hr)
    if any(value is not None and round(value) > activity_constants.MAX_WHOLE for value in whole_numbers):
        raise core_exceptions.InvalidInputError("A distance, elevation or heart rate of the activity is too large")
    speeds = (row.average_speed, row.max_speed)
    # The pace is the inverse of the average speed, so a speed too slow has a pace the column cannot hold.
    if any(value is not None and value >= activity_constants.DECIMAL_CEILING for value in speeds) or (
        row.average_speed and row.average_speed <= 1 / activity_constants.DECIMAL_CEILING
    ):
        raise core_exceptions.InvalidInputError("A speed or pace of the activity is beyond what an activity holds")


@dataclass(frozen=True)
class StravaBulkImportSource(activity_ingestion_integration.BulkImportSource):
    """A file from a Strava bulk export.

    Attributes:
        strava_activities: The parsed Strava ``activities.csv``.
        gear_nickname_to_id: The user's gear ids by gear key (name, ignoring case and spacing), used to resolve
            the gear named in the CSV.
        read_member: Reads a member of the archive by name, to reach the photos and the other copies of a multisport
            file.
    """

    strava_activities: StravaActivitiesManifest | None = None
    gear_nickname_to_id: dict[str, list[uuid.UUID]] | None = None
    read_member: activity_ingestion_integration.ArchiveMemberReader | None = None
    _member_hashes: dict[str, str | None] = field(default_factory=dict, init=False, repr=False, compare=False)
    _fileless: dict[str, StravaManifestRow] = field(default_factory=dict, init=False, repr=False, compare=False)
    _sports: dict[str, activity_constants.ActivityType | None] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    def _fileless_rows(self) -> dict[str, StravaManifestRow]:
        """Name the manifest's rows without a file by their entry ids, read from the manifest once per batch.

        A row's id is ``manifest:`` and its Strava activity id. A row without a valid Strava activity id has no id to
        resume or repeat by, so it is named by its place among the rows without a file, which is stable for the archive
        being imported; a repeat of the import finds it by its effort. A Strava activity id the manifest lists twice is
        imported once, from the first row.

        Returns:
            The rows by entry id.
        """
        if self.strava_activities is not None and not self._fileless:
            for index, row in enumerate(self.strava_activities.without_file):
                if row.strava_activity_id is None:
                    entry_id = f"{_FILELESS_ENTRY_PREFIX}row-{index:06d}"
                else:
                    entry_id = f"{_FILELESS_ENTRY_PREFIX}{row.strava_activity_id}"
                self._fileless.setdefault(entry_id, row)
        return self._fileless

    def fileless_entries(self) -> list[str]:
        """List the activities the manifest lists without a file, which the import stores from their rows.

        Returns:
            The entry ids, sorted.
        """
        return sorted(self._fileless_rows())

    def _sport_of_the_files(self, sport: str) -> activity_constants.ActivityType | None:
        """Return what a sport Endurain does not know by name is, from the export's files of that sport.

        The export names sports in the athlete's language, and its files, which are stored before the activities
        without one, say what they are.

        Args:
            sport: The ``Activity Type`` as written.

        Returns:
            The type most of those activities have, or ``None`` when the export has no stored file of that sport.
        """
        if self.strava_activities is None or self.user_id is None or not sport.strip():
            return None
        if sport not in self._sports:
            ids = [
                str(row.strava_activity_id)
                for rows in self.strava_activities.by_filename.values()
                for row in rows
                if row.activity_type == sport and row.strava_activity_id is not None
            ]
            with core_database.SessionLocal() as db:
                types = activity_integration.list_provider_activity_types(
                    self.user_id, activity_constants.SOURCE_KIND_STRAVA, ids[:_SPORT_SAMPLE], db
                )
            # A multisport activity carries the id of its first leg, so its type says nothing about the leg's sport.
            counted = Counter(kind for kind in types if kind is not activity_constants.ActivityType.MULTISPORT)
            self._sports[sport] = counted.most_common(1)[0][0] if counted else None
        return self._sports[sport]

    def build_fileless_activity(
        self, entry_id: str, timezone: str | None
    ) -> activity_ingestion_integration.FilelessActivity:
        """Build the activity a manifest row without a file describes.

        The row's name, type (for a sport Endurain does not know by name, the one the files of that sport have, or
        Workout), start, elapsed and moving time, distance, heart rate, speed, pace, elevation, description, notes,
        perceived exertion and gear. Calories are left for Endurain to estimate, and the activity has no streams or
        components, as no file records them.

        Args:
            entry_id: The entry id, one of :meth:`fileless_entries`.
            timezone: The importing user's timezone.

        Returns:
            The activity and the metadata of its row.

        Raises:
            NotFoundError: When the manifest has no such row.
            InvalidInputError: When the row's date cannot be read, its elapsed time is missing, zero or longer than a
                manual entry may last, or its distance is missing, or a value is beyond what an activity holds, or the
                values do not make an activity.
        """
        row = self._fileless_rows().get(entry_id)
        if row is None or self.user_id is None:
            raise core_exceptions.NotFoundError(f"The export lists no activity {entry_id}")
        if row.start is None:
            raise core_exceptions.InvalidInputError("The date of the activity cannot be read")
        if not row.elapsed_time:
            raise core_exceptions.InvalidInputError("The elapsed time of the activity is missing, invalid or zero")
        if row.distance is None:
            raise core_exceptions.InvalidInputError("The distance of the activity is missing or invalid")
        _refuse_unstorable_row(row)
        metadata = _row_metadata(row, self.gear_nickname_to_id)
        activity_type = (
            metadata.activity_type
            or self._sport_of_the_files(row.activity_type)
            or activity_constants.ActivityType.WORKOUT
        )
        average_speed = row.average_speed
        try:
            activity = activity_contracts.ActivityCore.model_validate(
                {
                    "user_id": self.user_id,
                    "name": metadata.name or activity_type.name.replace("_", " ").title(),
                    "activity_type": activity_type,
                    "start_time": row.start,
                    "end_time": row.start + timedelta(seconds=row.elapsed_time),
                    "timezone": timezone,
                    "total_elapsed_time": row.elapsed_time,
                    "total_timer_time": row.moving_time if row.moving_time is not None else row.elapsed_time,
                    "distance": round(row.distance),
                    "average_hr": None if row.average_hr is None else round(row.average_hr),
                    "max_hr": None if row.max_hr is None else round(row.max_hr),
                    "average_speed": average_speed,
                    "max_speed": row.max_speed,
                    "pace": 1 / average_speed if average_speed else None,
                    "elevation_gain": None if row.elevation_gain is None else round(row.elevation_gain),
                    "elevation_loss": None if row.elevation_loss is None else round(row.elevation_loss),
                    "description": (metadata.description or "")[:_MAX_TEXT_LENGTH] or None,
                    "private_notes": (metadata.private_notes or "")[:_MAX_TEXT_LENGTH] or None,
                    "workout_rpe": metadata.workout_rpe,
                }
            )
        except ValidationError as err:
            raise core_exceptions.InvalidInputError("The values of the activity are not valid") from err
        return activity_ingestion_integration.FilelessActivity(activity=activity, metadata=metadata)

    def metadata_for(
        self, file_base_name: str, activity: activity_contracts.ActivityCore
    ) -> activity_ingestion_integration.BulkImportMetadata:
        """Build the supplemental metadata from the matching ``activities.csv`` row.

        Args:
            file_base_name: The original (pre-decompression) base filename, which
                is the key into the ``activities.csv`` data.
            activity: The parsed activity; the row is found by the file, and ``should_import`` checks its start.

        Returns:
            The metadata, the default (nothing known) when the export has no manifest.
        """
        if self.strava_activities is None:
            return super().metadata_for(file_base_name, activity)
        return build_metadata(file_base_name, self.strava_activities, self.gear_nickname_to_id)

    def apply_metadata(
        self,
        activity: activity_contracts.ActivityCore,
        activity_metadata: activity_ingestion_integration.BulkImportMetadata,
    ) -> None:
        """Apply the row's name, description, notes and exertion, and its activity type where it adds information.

        The exertion is applied only where the file records none.

        The file's type is finer than Strava's (lap or open water swimming, mountain bike or road), and Strava's
        Workout is its catch-all, so neither replaces it. A sport the file's type is not (a walk Strava records as
        a run, Crossfit for a workout) is the athlete's correction on Strava and replaces it. A multisport
        activity is compatible with every type, so it keeps its own.

        Args:
            activity: The parsed activity to enrich, mutated in place.
            activity_metadata: Metadata from :meth:`metadata_for`.
        """
        super().apply_metadata(activity, activity_metadata)
        # Perceived exertion is the athlete's own input, so a file that records one keeps it.
        if activity.workout_rpe is None and activity_metadata.workout_rpe is not None:
            activity.workout_rpe = activity_metadata.workout_rpe
        csv_type = activity_metadata.activity_type
        if csv_type is None or csv_type is activity_constants.ActivityType.WORKOUT:
            return
        if not activity_constants.sports_compatible(csv_type.stored, activity.activity_type.stored):
            activity.activity_type = csv_type

    def group_metadata(
        self,
        file_base_name: str,
        parent: activity_contracts.ActivityCore,
        legs: Sequence[activity_contracts.ActivityCore],
        content_hash: str,
    ) -> activity_ingestion_integration.GroupMetadata:
        """Give each leg of a multisport file the ``activities.csv`` row that lists it, and the parent the first's name.

        Strava lists each leg as an activity of its own, dated at the leg's start, with a copy of the whole file per
        row. The rows of this file are those dated exactly at a leg's start whose member is this file: the copy's own,
        and any other whose member has the file's content. Every copy comes to the same answer, so it does not matter
        which one stores the group. The parent takes the name and description of the row at its start, the first leg's.

        A row of this copy that is dated at no leg's start is counted unmatched; a row whose copy is missing from the
        archive, or holds other content, gives its leg nothing.

        Args:
            file_base_name: The original base filename, the key of the copy's own row.
            parent: The parsed multisport activity.
            legs: Its legs, in leg order.
            content_hash: The SHA-256 of the decompressed file.

        Returns:
            The metadata of the parent and of each leg.
        """
        manifest = self.strava_activities
        if manifest is None:
            return super().group_metadata(file_base_name, parent, legs, content_hash)
        own = manifest.row_for(file_base_name)
        no_legs = (activity_ingestion_integration.BulkImportMetadata(),) * len(legs)
        if own is not None and own.start is None:
            # A date written in another language cannot be placed on a leg; the copy that stores the group names it.
            logger.warning(
                "Bulk file import: unreadable start date in activities.csv, the multisport legs take nothing from it",
                extra=core_logger.context(console=True, file_name=file_base_name),
            )
            own_metadata = _row_metadata(own, self.gear_nickname_to_id)
            return activity_ingestion_integration.GroupMetadata(
                parent=_parent_metadata(own_metadata, own_metadata.strava_activity_id), legs=no_legs, unmatched=1
            )
        leg_starts = [
            activity_integration.source_session_start(core_timezone.to_utc_aware(leg.start_time)) for leg in legs
        ]
        leg_rows = self._rows_of_legs(leg_starts, manifest, own, file_base_name, content_hash)
        placed = own is not None and any(row is own for row in leg_rows)
        # A row at some leg's start is placed on a leg or left to another copy; a row at none is unmatched.
        unmatched = int(own is not None and own.start not in leg_starts)
        if unmatched:
            logger.warning(
                "Bulk file import: a multisport file's row is dated at none of its legs' starts, so it is not used",
                extra=core_logger.context(console=True, file_name=file_base_name),
            )
        leg_metadata = tuple(
            _row_metadata(row, self.gear_nickname_to_id)
            if row is not None
            else activity_ingestion_integration.BulkImportMetadata()
            for row in leg_rows
        )
        # The copy's own row names a Strava activity of the file whether or not a leg took it.
        unplaced_id = None if own is None or placed or own.strava_activity_id is None else str(own.strava_activity_id)
        return activity_ingestion_integration.GroupMetadata(
            parent=_parent_metadata(
                leg_metadata[0] if leg_metadata else activity_ingestion_integration.BulkImportMetadata(), unplaced_id
            ),
            legs=leg_metadata,
            unmatched=unmatched,
        )

    def _rows_of_legs(
        self,
        leg_starts: Sequence[datetime],
        manifest: StravaActivitiesManifest,
        own: StravaManifestRow | None,
        file_base_name: str,
        content_hash: str,
    ) -> list[StravaManifestRow | None]:
        """Pick each leg's row among those dated exactly at its start whose member is the file being imported.

        The rows at a start are taken in manifest order, the copy's own member counting as the file without a read and
        the others by their content, and a row serves one leg, so every copy of the file picks the same rows.

        Args:
            leg_starts: The start of each leg, in leg order.
            manifest: The parsed manifest.
            own: The copy's own row, or ``None`` when the manifest does not list it.
            file_base_name: The base name of the file being imported.
            content_hash: The SHA-256 of that file, decompressed.

        Returns:
            The row of each leg, ``None`` for a leg no row of this file is dated at.
        """
        taken: list[StravaManifestRow] = []
        leg_rows: list[StravaManifestRow | None] = []
        for start in leg_starts:
            leg_row = next(
                (
                    row
                    for row in manifest.by_date.get(start, [])
                    if not any(row is used for used in taken)
                    and (row is own or self._member_has_content(row.filename, content_hash))
                ),
                None,
            )
            if leg_row is not None:
                taken.append(leg_row)
            leg_rows.append(leg_row)
        return leg_rows

    def _member_has_content(self, filename: str, content_hash: str) -> bool:
        """Say whether an activity file of the archive has the given content, reading it at most once per batch.

        Args:
            filename: The base name of the member, in the ``activities`` folder.
            content_hash: The SHA-256 of the content, decompressed.

        Returns:
            ``True`` when the member is in the archive, can be read within the size an activity file may have, and
            its decompressed content has the hash.
        """
        if filename not in self._member_hashes:
            self._member_hashes[filename] = self._hash_member(filename)
        return self._member_hashes[filename] == content_hash

    def _hash_member(self, filename: str) -> str | None:
        """Hash the decompressed content of an activity file of the archive.

        Args:
            filename: The base name of the member, in the ``activities`` folder.

        Returns:
            The SHA-256, or ``None`` when the member is not in the archive or cannot be read.
        """
        if self.read_member is None:
            return None
        try:
            data = self.read_member(f"{_ACTIVITIES_FOLDER}/{filename}", file_uploads.MAX_READ_MEMBER_BYTES)
            if data is None:
                return None
            return file_uploads.sha256_activity_bytes(data, gzipped=filename.lower().endswith(".gz"))
        except (core_exceptions.DomainError, *activity_ingestion_integration.UNREADABLE_MEMBER_ERRORS) as err:
            logger.warning(
                "Bulk file import: an activity file listed at a multisport leg's start cannot be read from the export",
                extra=core_logger.context(console=True, file_name=filename, error_type=type(err).__name__),
            )
            return None

    def should_import(
        self,
        activity: activity_contracts.ActivityCore,
        activity_metadata: activity_ingestion_integration.BulkImportMetadata,
        *,
        activities_in_file: int,
    ) -> bool:
        """Whether one activity parsed from a multi-activity file should be imported.

        The ``activities.csv`` row identifies which activity inside the file this
        listing refers to, by start time; the others are duplicates of listings
        handled elsewhere in the run.

        Args:
            activity: The parsed activity under consideration.
            activity_metadata: Metadata from :meth:`metadata_for`.
            activities_in_file: How many activities the file yielded.

        Returns:
            ``True`` to import, ``False`` to skip as a duplicate listing.
        """
        if activities_in_file <= 1 or self.strava_activities is None or not activity_metadata.listed:
            return True
        if activity_metadata.match_start is None:
            # A date written in another language cannot be compared; importing may duplicate, skipping loses data.
            logger.warning(
                "Bulk file import: unreadable start date in activities.csv, importing the activity",
                extra=core_logger.context(console=True),
            )
            return True
        # ``ActivityCore`` normalizes start_time to an aware UTC datetime at construction, but accepts a string, so
        # go through the shared coercion rather than assuming either.
        if activity_metadata.match_start == core_timezone.to_utc_aware(activity.start_time):
            return True
        logger.debug(
            "Bulk activity import of multi-activity .fit file: skipping likely duplicate import. "
            "Start time does not align with start time for this .fit file in the Strava activities.csv file.",
            extra=core_logger.context(console=True),
        )
        return False

    def import_side_artifacts(
        self,
        created_activities: list[activity_schema.ActivityRead],
        file_base_name: str,
        db: Session,
    ) -> None:
        """Attach the photos the export ships alongside the activity file.

        Even a multi-activity ``.fit`` is handled correctly by attaching to the
        last created activity — a Strava export's activity directory holds one
        imported activity per file.

        Args:
            created_activities: Activities persisted from the file, in order.
            file_base_name: The file's original base name (the ``activities.csv``
                lookup key), or the id of an entry without a file.
            db: Database session.
        """
        if self.strava_activities is None or not created_activities or self.read_member is None:
            return
        fileless_row = self._fileless_rows().get(file_base_name)
        if fileless_row is not None and created_activities[-1].id is not None:
            import_row_media(fileless_row, created_activities[-1].id, file_base_name, self.read_member, db)
            return
        import_media_from_strava_bulk_export(
            self.strava_activities,
            created_activities[-1],
            file_base_name,
            self.read_member,
            db,
        )


def _parent_metadata(
    first_leg: activity_ingestion_integration.BulkImportMetadata, strava_activity_id: str | None
) -> activity_ingestion_integration.BulkImportMetadata:
    """Build a multisport parent's metadata: the name and description of its first leg's row, and a Strava id.

    Args:
        first_leg: The metadata of the row dated at the parent's start.
        strava_activity_id: The Strava activity of a row that no leg took, which is the file's too, or ``None``.

    Returns:
        The metadata, without what belongs to the leg (note, type, gear).
    """
    return activity_ingestion_integration.BulkImportMetadata(
        listed=first_leg.listed,
        name=first_leg.name,
        description=first_leg.description,
        strava_activity_id=strava_activity_id,
    )


def _is_activity_member(member_name: str) -> bool:
    """Whether an archive member is an activity file of a Strava export.

    Args:
        member_name: The member's path inside the archive.

    Returns:
        True for a supported file directly inside the ``activities`` folder at the archive root; a folder of that
        name deeper down, or under ``__MACOSX/``, does not count.
    """
    parts = member_name.split("/")
    return (
        len(parts) == 2
        and parts[0] == _ACTIVITIES_FOLDER
        and not parts[1].startswith(".")
        and os.path.splitext(parts[1])[1].lower() in core_config.SUPPORTED_FILE_FORMATS
    )


def _is_export_member(member_name: str) -> bool:
    """Whether a file in the drop folder belongs to a Strava export.

    Args:
        member_name: The file's path relative to the folder.

    Returns:
        True for the manifest, a gear file, an activity file or a photo.
    """
    top = member_name.split("/", 1)[0]
    return (
        member_name
        in (
            strava_constants.BULK_IMPORT_ACTIVITIES_FILE,
            strava_constants.BULK_IMPORT_BIKES_FILE,
            strava_constants.BULK_IMPORT_SHOES_FILE,
            strava_constants.BULK_IMPORT_COMPONENTS_FILE,
        )
        or _is_activity_member(member_name)
        or (top == MEDIA_FOLDER and "/" in member_name)
    )


def _check_layout(member_names: Collection[str]) -> None:
    """Refuse an archive whose ``activities.csv`` is not at its top level.

    Args:
        member_names: Every member name of the archive, ``/``-separated.

    Raises:
        ExportInFolderError: When the export is one folder down, as zipping its folder instead of its contents does.
        MissingManifestError: When there is no ``activities.csv`` and the export is not inside a folder either.
    """
    names = [name for name in member_names if not name.startswith("__MACOSX/")]
    if strava_constants.BULK_IMPORT_ACTIVITIES_FILE in names:
        return
    wrapped_manifest = f"/{strava_constants.BULK_IMPORT_ACTIVITIES_FILE}"
    for name in names:
        parts = name.split("/")
        if (len(parts) == 2 and name.endswith(wrapped_manifest)) or (
            len(parts) == 3 and parts[1] == _ACTIVITIES_FOLDER
        ):
            raise core_exceptions.ExportInFolderError(
                "The export must have activities.csv at the top level of the archive: zip the export's contents, "
                "not the folder that holds them"
            )
    raise core_exceptions.MissingManifestError("The archive has no activities.csv: it is not a Strava export")


def _build_source(
    user_id: uuid.UUID,
    read_member: activity_ingestion_integration.ArchiveMemberReader,
    _member_names: Collection[str],
) -> StravaBulkImportSource:
    """Build the source for one batch from the export's manifest and the user's gear.

    Args:
        user_id: The importing user.
        read_member: Reads a member of the archive by name.
        _member_names: The archive's member names; the manifest's name is fixed, so they are not needed.

    Returns:
        The source applied to every file of the batch.

    Raises:
        MissingManifestError: When the archive has no ``activities.csv``.
        UnknownExportLayoutError: When the columns of its ``activities.csv`` are not those of a Strava export.
        InvalidInputError: When its ``activities.csv`` cannot be read.
    """
    manifest = read_member(strava_constants.BULK_IMPORT_ACTIVITIES_FILE, core_text_imports.DEFAULT_MAX_BYTES)
    if manifest is None:
        raise core_exceptions.MissingManifestError("The export has no activities.csv")
    with tempfile.TemporaryDirectory(prefix="strava-manifest-") as work_dir:
        path = os.path.join(work_dir, strava_constants.BULK_IMPORT_ACTIVITIES_FILE)
        with open(path, "wb") as handle:
            handle.write(manifest)
        strava_activities = parse_activities_manifest(path)
    if strava_activities is None:
        raise core_exceptions.InvalidInputError("The export's activities.csv could not be read")

    with core_database.SessionLocal() as db:
        gear = create_gear_dictionary_for_bulk_import(user_id, db)

    return StravaBulkImportSource(
        user_id=user_id,
        strava_activities=strava_activities,
        gear_nickname_to_id=gear,
        read_member=read_member,
    )


def drop_directory_for(user_id: uuid.UUID) -> str:
    """Return the directory one user drops their Strava export in.

    Per user, so an import never ingests another user's export and attributes it to whoever started it.

    Args:
        user_id: The owning user's id. A UUID, so the value can only ever be a single path segment.

    Returns:
        Absolute path of that user's Strava-export directory.
    """
    return f"{core_config.settings.FILES_DIR}/{strava_constants.BULK_IMPORT_DIR_NAME}/{user_id}"


def register_bulk_import_format() -> None:
    """Register the Strava export layout with activity ingestion."""
    activity_ingestion_integration.register_bulk_import_format(
        activity_ingestion_integration.BulkImportFormat(
            name=strava_constants.BULK_IMPORT_FORMAT_NAME,
            is_activity_member=_is_activity_member,
            is_export_member=_is_export_member,
            drop_directory=drop_directory_for,
            build_source=_build_source,
            check_layout=_check_layout,
            entries_without_files=True,
            import_gear=strava_gear_service.import_export_gear,
        )
    )
