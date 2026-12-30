"""Garmin-export bulk import: the export's activity files, completed from its summary, with its gear and health history.

A Garmin account export holds the activity files the user uploaded or recorded, which carry generic names, in ZIPs
inside the export, among the watch's monitoring and sleep files. ``*_summarizedActivities.json`` parts list every
activity, and every leg of a multisport one, with its Garmin Connect id, name, type and start, and ``*_gear.json`` the
gear. Each imported activity is matched to its summary entry by start time, takes what the entry says that its file
does not, and records the Garmin Connect id, so a later Garmin Connect sync recognises the activity instead of storing
it again.
"""

import math
import os
import re
import uuid
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from sqlalchemy.orm import Session

import core.config as core_config
import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import core.text_imports as core_text_imports
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.export_health_service as garmin_export_health_service
import modules.integrations.garmin.gear_service as garmin_gear_service
import modules.users.users_default_gear.integration_service as users_default_gear_integration

#: The key of each summary part's object that holds its list of activities.
_SUMMARY_ENTRIES_KEY = "summarizedActivitiesExport"


@dataclass(frozen=True)
class GarminSummaryEntry:
    """One activity a Garmin export's summary lists.

    Attributes:
        activity_id: The Garmin Connect activity id, as text.
        name: The activity's name in Garmin Connect, or ``None`` when it has none.
        garmin_type: Garmin Connect's key of the activity's type, such as ``trail_running``, or ``None`` when it has
            none or one Endurain does not have.
        description: The description, cut to what an activity stores, or ``None``.
        workout_rpe: The perceived exertion, from 10 to 100 as Endurain stores it, or ``None``.
        workout_feeling: The feeling, from 0 to 100 as Endurain stores it, or ``None``.
        parent_id: For a leg of a multisport activity, the Garmin Connect id of that activity; ``None`` otherwise.
    """

    activity_id: str
    name: str | None = None
    garmin_type: str | None = None
    description: str | None = None
    workout_rpe: int | None = None
    workout_feeling: int | None = None
    parent_id: str | None = None


@dataclass(frozen=True)
class GarminBulkImportSource(activity_ingestion_integration.BulkImportSource):
    """A bulk import of a Garmin export, with its summary indexed by start.

    Attributes:
        entries_by_second: The summary's top-level entries by their start in whole Unix seconds; ``None`` where
            several different activities start in the same second, so none of them is applied.
        legs_by_parent: The entries of the legs of each multisport activity, by the activity's Garmin Connect id, in
            the same form.
        gear: What the export says the user's gear is used for.
    """

    entries_by_second: dict[int, GarminSummaryEntry | None] = field(default_factory=dict)
    legs_by_parent: dict[str, dict[int, GarminSummaryEntry | None]] = field(default_factory=dict)
    gear: garmin_gear_service.ExportGearUse = field(default_factory=garmin_gear_service.ExportGearUse)

    def metadata_for(
        self, file_base_name: str, activity: activity_contracts.ActivityCore
    ) -> activity_ingestion_integration.BulkImportMetadata:
        """Build the metadata of the summary entry the activity's start matches.

        An entry starting in the same second matches; otherwise the only entry within the tolerance does. Two
        entries that could both be the activity match neither, so close activities never swap names.

        Args:
            file_base_name: The original base filename, which the summary does not list.
            activity: The parsed activity, matched by its start.

        Returns:
            The entry's metadata, or the default (nothing known) when no single entry matches.
        """
        second = _start_second(activity)
        entry = self.entries_by_second[second] if second in self.entries_by_second else self._only_entry_near(second)
        if entry is None:
            return super().metadata_for(file_base_name, activity)
        return replace(self._entry_metadata(entry, activity), garmin_activity_id=entry.activity_id)

    def group_metadata(
        self,
        file_base_name: str,
        parent: activity_contracts.ActivityCore,
        legs: Sequence[activity_contracts.ActivityCore],
        content_hash: str,
    ) -> activity_ingestion_integration.GroupMetadata:
        """Build the metadata of a multisport file: its own entry's, and for each leg that of the leg's entry.

        The summary lists the legs under their activity, and each starts in the second its leg does. Garmin Connect
        syncs a multisport activity as a whole, so a leg does not take its entry's Garmin Connect id.

        Args:
            file_base_name: The original base filename.
            parent: The parsed multisport activity.
            legs: Its legs, in leg order.
            content_hash: The SHA-256 of the decompressed file.

        Returns:
            The metadata of the activity and of each leg, the default for a leg no single entry matches, and how many
            leg entries match none.
        """
        parent_metadata = self.metadata_for(file_base_name, parent)
        entries = self.legs_by_parent.get(parent_metadata.garmin_activity_id or "", {})
        seconds = [_start_second(leg) for leg in legs]
        return activity_ingestion_integration.GroupMetadata(
            parent=parent_metadata,
            legs=tuple(
                activity_ingestion_integration.BulkImportMetadata()
                if (entry := entries.get(second)) is None
                else self._entry_metadata(entry, leg)
                for leg, second in zip(legs, seconds, strict=True)
            ),
            unmatched=len(entries.keys() - set(seconds)),
        )

    def apply_metadata(
        self,
        activity: activity_contracts.ActivityCore,
        activity_metadata: activity_ingestion_integration.BulkImportMetadata,
    ) -> None:
        """Apply the entry's name, description and ratings, and its type where it replaces the file's.

        Args:
            activity: The parsed activity to enrich, mutated in place.
            activity_metadata: Metadata from :meth:`metadata_for` or :meth:`group_metadata`.
        """
        super().apply_metadata(activity, activity_metadata)
        if activity_metadata.activity_type is not None:
            activity.activity_type = activity_metadata.activity_type

    def finish(self, db: Session) -> None:
        """Make the export's default gear the user's, for the activity types that have none.

        Set after the export's activities, so one that Garmin Connect lists without gear is not given it.

        Args:
            db: Database session; the caller commits.
        """
        if self.user_id is not None:
            users_default_gear_integration.fill_default_gear(self.gear.defaults, self.user_id, db)

    def _entry_metadata(
        self, entry: GarminSummaryEntry, activity: activity_contracts.ActivityCore
    ) -> activity_ingestion_integration.BulkImportMetadata:
        """Build what a summary entry says about its activity or leg, besides its Garmin Connect id.

        Args:
            entry: The entry.
            activity: The parsed activity or leg.

        Returns:
            The metadata; its type is set only when it replaces the file's.
        """
        return activity_ingestion_integration.BulkImportMetadata(
            listed=True,
            name=entry.name,
            description=entry.description,
            activity_type=_replacing_type(entry.garmin_type, activity.activity_type),
            workout_rpe=entry.workout_rpe,
            workout_feeling=entry.workout_feeling,
            gear_ids=self.gear.by_activity.get(entry.activity_id, ()),
        )

    def _only_entry_near(self, second: int) -> GarminSummaryEntry | None:
        """Return the one entry starting within the tolerance of a second, or ``None`` when there is not one.

        Args:
            second: The activity's start in whole Unix seconds.

        Returns:
            The entry, or ``None`` when none or several start that close.
        """
        tolerance = garmin_constants.BULK_IMPORT_START_TOLERANCE_SECONDS
        near = [
            self.entries_by_second[candidate]
            for candidate in range(second - tolerance, second + tolerance + 1)
            if candidate in self.entries_by_second
        ]
        return near[0] if len(near) == 1 else None


def _start_second(activity: activity_contracts.ActivityCore) -> int:
    """Return an activity's start in whole Unix seconds, as the summary is indexed.

    Args:
        activity: The parsed activity.

    Returns:
        The second.
    """
    return math.floor(activity.start_time.timestamp())


def _replacing_type(
    garmin_type: str | None, file_type: activity_constants.ActivityType
) -> activity_constants.ActivityType | None:
    """Return the type of an activity in Garmin Connect when it replaces the one its file has.

    The athlete can correct the type in Garmin Connect, and its types are as fine as a file's, so it wins. A generic
    one of the file's own sport says less than the file and does not. Whether an activity is a multisport one follows
    from its file having legs, never from the type.

    Args:
        garmin_type: Garmin Connect's key of the type, or ``None``.
        file_type: The type the file parsed to.

    Returns:
        The type to store, or ``None`` to keep the file's.
    """
    corrected = None if garmin_type is None else garmin_gear_service.activity_type_of(garmin_type)
    multisport = activity_constants.ActivityType.MULTISPORT
    if garmin_type is None or corrected is None or multisport in (corrected, file_type):
        return None
    if garmin_type in garmin_constants.GENERIC_ACTIVITY_TYPES and activity_constants.sports_compatible(
        corrected.stored, file_type.stored
    ):
        return None
    return corrected


def _is_activity_member(member_name: str) -> bool:
    """Whether an export member is an activity file, wherever the export keeps it.

    Args:
        member_name: The member's path inside the export.

    Returns:
        True for a supported activity file that is not hidden or operating-system metadata.
    """
    return activity_ingestion_integration.is_activity_file_member(member_name)


def _is_summary_member(member_name: str) -> bool:
    """Whether an export member is a part of the summary that lists the activities.

    Args:
        member_name: The member's path inside the export.

    Returns:
        True for a visible ``*_summarizedActivities.json`` file.
    """
    base = os.path.basename(member_name)
    return (
        base.endswith(garmin_constants.BULK_IMPORT_SUMMARY_SUFFIX)
        and not base.startswith(".")
        and not member_name.startswith("__MACOSX/")
    )


def _is_export_member(member_name: str) -> bool:
    """Whether a member belongs to the import: an activity file, a ZIP of them, the summary, the gear or health data.

    Args:
        member_name: The member's path inside the export.

    Returns:
        True for the members the import reads; the rest of the account export stays out of it.
    """
    return (
        _is_activity_member(member_name)
        or core_file_uploads.is_opened_archive(member_name, garmin_constants.BULK_IMPORT_NESTED_ARCHIVES)
        or _is_summary_member(member_name)
        or garmin_gear_service.is_export_gear_file(member_name)
        or garmin_export_health_service.is_export_health_file(member_name)
    )


def _check_layout(member_names: Collection[str]) -> None:
    """Refuse an archive or folder with neither the summary that lists its activities nor a file of health history.

    An export of somebody who records no activities has the health files alone.

    Args:
        member_names: Every member name of the archive, ``/``-separated.

    Raises:
        MissingManifestError: When no member is either.
    """
    if not any(
        _is_summary_member(name) or garmin_export_health_service.is_export_health_file(name) for name in member_names
    ):
        raise core_exceptions.MissingManifestError(
            "The export has no summarizedActivities.json and no health files: it is not a Garmin data export"
        )


def _part_entries(content: bytes) -> list[Any]:
    """Return the activities one summary part lists.

    Args:
        content: The part's bytes.

    Returns:
        The part's entries, unvalidated.

    Raises:
        InvalidInputError: When the part is not a Garmin summary, or holds more than an import keeps in memory.
    """
    try:
        parts = core_text_imports.JsonBudget(garmin_constants.BULK_IMPORT_MAX_JSON_VALUES).load(content)
    except (ValueError, core_exceptions.PayloadTooLargeError) as err:
        raise core_exceptions.InvalidInputError("The export's activity summary is not readable") from err
    if not isinstance(parts, list) or not all(
        isinstance(part, dict) and isinstance(part.get(_SUMMARY_ENTRIES_KEY), list) for part in parts
    ):
        raise core_exceptions.InvalidInputError("The export's activity summary is not readable")
    return [entry for part in parts for entry in part[_SUMMARY_ENTRIES_KEY]]


def _summary_entries(
    read_member: activity_ingestion_integration.ArchiveMemberReader, member_names: Collection[str]
) -> Iterator[Any]:
    """Read the summary part by part, so only one part is in memory at a time.

    Args:
        read_member: Reads a member of the archive by name.
        member_names: The archive's member names, among which the summary parts are found.

    Yields:
        Each entry of every part, unvalidated.

    Raises:
        InvalidInputError: When a part is not readable.
    """
    for name in sorted(filter(_is_summary_member, member_names)):
        content = read_member(name, core_file_uploads.MAX_READ_MEMBER_BYTES)
        if content is None:
            raise core_exceptions.InvalidInputError("The export's activity summary is not readable")
        yield from _part_entries(content)


def _entry_start_second(entry: dict[str, Any]) -> int | None:
    """Return an entry's start in whole Unix seconds.

    Args:
        entry: One summary entry.

    Returns:
        The start, or ``None`` when the entry has no usable ``startTimeGmt`` (milliseconds since the epoch).
    """
    value = entry.get("startTimeGmt")
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return math.floor(value / 1000)


def _whole_number(value: object, lowest: int, highest: int) -> int | None:
    """Return a number of an entry if it is on its scale.

    Args:
        value: The entry's value.
        lowest: The lowest value of the scale.
        highest: The highest.

    Returns:
        The number, or ``None`` when the value is not a whole number on the scale.
    """
    if isinstance(value, bool) or not isinstance(value, int | float) or not lowest <= value <= highest:
        return None
    return int(value) if value == int(value) else None


def _text(value: object) -> str | None:
    """Return a text of an entry if it can be stored.

    Args:
        value: The entry's value.

    Returns:
        The text, or ``None`` when the value is not text, is blank or holds a NUL. Storing it cuts it to its column.
    """
    if not isinstance(value, str) or "\x00" in value:
        return None
    return value.strip() or None


def _provider_id(value: object) -> str | None:
    """Return a Garmin Connect activity id of an entry if it is one.

    Args:
        value: The entry's value.

    Returns:
        The id as text, or ``None``.
    """
    if isinstance(value, bool) or not isinstance(value, int | str):
        return None
    return str(value) if re.fullmatch(activity_contracts.PROVIDER_ACTIVITY_ID_PATTERN, str(value)) else None


def _entry_of(entry: dict[str, Any]) -> GarminSummaryEntry | None:
    """Return what an entry says, if it has a valid Garmin Connect id.

    Args:
        entry: One summary entry.

    Returns:
        The entry, or ``None`` when its ``activityId`` is not a Garmin Connect id.
    """
    activity_id = _provider_id(entry.get("activityId"))
    if activity_id is None:
        return None
    garmin_type = _text(entry.get("activityType"))
    if garmin_type is not None and garmin_gear_service.activity_type_of(garmin_type) is None:
        garmin_type = None
    return GarminSummaryEntry(
        activity_id=activity_id,
        name=core_text_imports.fit_display_name(_text(entry.get("name")) or "", activity_id) or None,
        garmin_type=None if garmin_type is None else garmin_type.lower(),
        description=(_text(entry.get("description")) or "")[: activity_constants.MAX_TEXT_LENGTH] or None,
        workout_rpe=_whole_number(entry.get("workoutRpe"), 10, 100),
        workout_feeling=_whole_number(entry.get("workoutFeel"), 0, 100),
        parent_id=_provider_id(entry.get("parentId")),
    )


def _index_entries(
    entries: Iterable[Any],
) -> tuple[dict[int, GarminSummaryEntry | None], dict[str, dict[int, GarminSummaryEntry | None]]]:
    """Index the summary's activities, and the legs of each multisport one, by their start second.

    An activity listed in several parts counts once; different activities in the same second mark the second ``None``.

    Args:
        entries: Every entry of every summary part.

    Returns:
        The top-level entries by their start in whole Unix seconds, and those of legs in the same form by the Garmin
        Connect id of their activity.

    Raises:
        InvalidInputError: When there are more of them than files an archive may hold.
    """
    indexed = 0
    activities: dict[int, GarminSummaryEntry | None] = {}
    legs_by_parent: dict[str, dict[int, GarminSummaryEntry | None]] = {}
    for raw in entries:
        if not isinstance(raw, dict):
            continue
        second = _entry_start_second(raw)
        entry = _entry_of(raw)
        if second is None or entry is None:
            continue
        if entry.parent_id is not None:
            index = legs_by_parent.setdefault(entry.parent_id, {})
        elif raw.get("parentId"):
            # A leg of an activity it does not name properly is no activity of its own.
            continue
        else:
            index = activities
        if second not in index:
            indexed += 1
            if indexed > core_file_uploads.MAX_ARCHIVE_MEMBERS:
                raise core_exceptions.InvalidInputError("The export's activity summary lists too many activities")
            index[second] = entry
        elif (listed := index[second]) is not None and listed.activity_id != entry.activity_id:
            index[second] = None
    return activities, legs_by_parent


def _build_source(
    user_id: uuid.UUID,
    read_member: activity_ingestion_integration.ArchiveMemberReader,
    member_names: Collection[str],
) -> GarminBulkImportSource:
    """Build the source for one batch from the export's summary parts and its list of gear.

    Args:
        user_id: The importing user.
        read_member: Reads a member of the archive by name.
        member_names: Every member of the archive, among which the summary parts are found.

    Returns:
        The source applied to every file of the batch.

    Raises:
        MissingManifestError: When the archive has neither a summary nor health files.
        InvalidInputError: When a part of the summary or the list of gear is not readable, or the summary lists too
            much.
        PayloadTooLargeError: When a file is over a size cap.
    """
    _check_layout(member_names)
    activities, legs_by_parent = _index_entries(_summary_entries(read_member, member_names))
    return GarminBulkImportSource(
        user_id=user_id,
        entries_by_second=activities,
        legs_by_parent=legs_by_parent,
        gear=garmin_gear_service.resolve_export_gear(user_id, read_member, member_names),
    )


def drop_directory_for(user_id: uuid.UUID) -> str:
    """Return the directory one user drops their Garmin export in.

    Per user, so an import never ingests another user's export and attributes it to whoever started it.

    Args:
        user_id: The owning user's id. A UUID, so the value can only ever be a single path segment.

    Returns:
        Absolute path of that user's Garmin-export directory.
    """
    return f"{core_config.settings.FILES_DIR}/{garmin_constants.BULK_IMPORT_DIR_NAME}/{user_id}"


def register_bulk_import_format() -> None:
    """Register the Garmin export layout with activity ingestion."""
    activity_ingestion_integration.register_bulk_import_format(
        activity_ingestion_integration.BulkImportFormat(
            name=garmin_constants.BULK_IMPORT_FORMAT_NAME,
            is_activity_member=_is_activity_member,
            is_export_member=_is_export_member,
            drop_directory=drop_directory_for,
            build_source=_build_source,
            check_layout=_check_layout,
            nested_archives=garmin_constants.BULK_IMPORT_NESTED_ARCHIVES,
            import_gear=garmin_gear_service.import_export_gear,
            import_health=garmin_export_health_service.import_export_health,
            is_health_member=garmin_export_health_service.is_export_health_file,
        )
    )
