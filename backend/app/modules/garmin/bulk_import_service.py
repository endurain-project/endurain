"""Garmin-export bulk import: activities named and linked to Garmin Connect from the export's summary.

A Garmin account export holds the activity files the user uploaded or recorded, which carry generic names, and
``*_summarizedActivities.json`` parts that list every activity with its Garmin Connect id, name and start. Each
imported activity is matched to its summary entry by start time, takes the entry's name, and records the
Garmin Connect id, so a later Garmin Connect sync recognises the activity instead of storing it again.
"""

import json
import math
import os
import re
import uuid
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

import core.config as core_config
import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.garmin.constants as garmin_constants

#: The key of each summary part's object that holds its list of activities.
_SUMMARY_ENTRIES_KEY = "summarizedActivitiesExport"


@dataclass(frozen=True)
class GarminSummaryEntry:
    """One activity a Garmin export's summary lists.

    Attributes:
        activity_id: The Garmin Connect activity id, as text.
        name: The activity's name in Garmin Connect, or ``None`` when it has none.
    """

    activity_id: str
    name: str | None


@dataclass(frozen=True)
class GarminBulkImportSource(activity_ingestion_integration.BulkImportSource):
    """A bulk import of a Garmin export, with its summary indexed by start.

    Attributes:
        entries_by_second: The summary's entries by their start in whole Unix seconds; ``None`` where several
            different activities start in the same second, so none of them is applied.
    """

    entries_by_second: dict[int, GarminSummaryEntry | None] = field(default_factory=dict)

    def metadata_for(
        self, file_base_name: str, activity: activity_contracts.ActivityCore
    ) -> activity_ingestion_integration.BulkImportMetadata:
        """Build the name and Garmin Connect id of the summary entry the activity's start matches.

        An entry starting in the same second matches; otherwise the only entry within the tolerance does. Two
        entries that could both be the activity match neither, so close activities never swap names.

        Args:
            file_base_name: The original base filename, which the summary does not list.
            activity: The parsed activity, matched by its start.

        Returns:
            The entry's name (when it has one) and Garmin Connect id, or the default (nothing known) when no
            single entry matches.
        """
        second = math.floor(activity.start_time.timestamp())
        entry = self.entries_by_second[second] if second in self.entries_by_second else self._only_entry_near(second)
        if entry is None:
            return super().metadata_for(file_base_name, activity)
        return activity_ingestion_integration.BulkImportMetadata(
            listed=True, name=entry.name or None, garmin_activity_id=entry.activity_id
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
    """Whether a member belongs to the import: an activity file or a summary part.

    Args:
        member_name: The member's path inside the export.

    Returns:
        True for the members the import reads; the rest of the account export stays out of it.
    """
    return _is_activity_member(member_name) or _is_summary_member(member_name)


def _summary_entries(content: bytes) -> list[Any]:
    """Return the activities one summary part lists.

    Args:
        content: The part's bytes.

    Returns:
        The part's entries, unvalidated.

    Raises:
        InvalidInputError: When the part is not a Garmin summary.
    """
    try:
        parts = json.loads(content)
    except ValueError as err:
        raise core_exceptions.InvalidInputError("The export's activity summary is not readable") from err
    if not isinstance(parts, list) or not all(
        isinstance(part, dict) and isinstance(part.get(_SUMMARY_ENTRIES_KEY), list) for part in parts
    ):
        raise core_exceptions.InvalidInputError("The export's activity summary is not readable")
    return [entry for part in parts for entry in part[_SUMMARY_ENTRIES_KEY]]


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


def _entry_of(entry: dict[str, Any]) -> GarminSummaryEntry | None:
    """Return the id and name of an entry that has a valid Garmin Connect id.

    Args:
        entry: One summary entry.

    Returns:
        The entry, or ``None`` when its ``activityId`` is not a Garmin Connect id.
    """
    activity_id = entry.get("activityId")
    if isinstance(activity_id, bool) or not isinstance(activity_id, int | str):
        return None
    if not re.fullmatch(activity_contracts.PROVIDER_ACTIVITY_ID_PATTERN, str(activity_id)):
        return None
    name = entry.get("name")
    return GarminSummaryEntry(
        activity_id=str(activity_id), name=(name.strip() or None) if isinstance(name, str) else None
    )


def _index_by_start(entries: list[Any]) -> dict[int, GarminSummaryEntry | None]:
    """Index the summary's top-level activities by their start second.

    A leg of a multisport activity is left out: its file is imported as part of its parent, which the summary
    lists too. An activity listed in several parts counts once; different activities in the same second mark
    the second ``None``.

    Args:
        entries: Every entry of every summary part.

    Returns:
        The entries by their start in whole Unix seconds.
    """
    index: dict[int, GarminSummaryEntry | None] = {}
    for raw in entries:
        if not isinstance(raw, dict) or raw.get("parentId"):
            continue
        second = _entry_start_second(raw)
        entry = _entry_of(raw)
        if second is None or entry is None:
            continue
        if second not in index:
            index[second] = entry
        elif (listed := index[second]) is not None and listed.activity_id != entry.activity_id:
            index[second] = None
    return index


def _build_source(
    user_id: uuid.UUID,
    read_member: activity_ingestion_integration.ArchiveMemberReader,
    member_names: Collection[str],
) -> GarminBulkImportSource:
    """Build the source for one batch from the export's summary parts.

    Args:
        user_id: The importing user.
        read_member: Reads a member of the archive by name.
        member_names: Every member of the archive, among which the summary parts are found.

    Returns:
        The source applied to every file of the batch.

    Raises:
        InvalidInputError: When the archive has no summary or a part of it is not readable.
    """
    summary_names = sorted(name for name in member_names if _is_summary_member(name))
    if not summary_names:
        raise core_exceptions.InvalidInputError("The export has no summarizedActivities.json")
    entries: list[Any] = []
    for name in summary_names:
        content = read_member(name, core_file_uploads.MAX_READ_MEMBER_BYTES)
        if content is None:
            raise core_exceptions.InvalidInputError("The export's activity summary is not readable")
        entries.extend(_summary_entries(content))
    return GarminBulkImportSource(user_id=user_id, entries_by_second=_index_by_start(entries))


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
        )
    )
