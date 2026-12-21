"""What an activity file came from — the ingestion pipeline's source context.

Ingestion is one pipeline fed by three different callers. Each passes exactly
one of the source objects below, so an illegal combination of flags cannot be
expressed, and the questions the pipeline asks ("where do failed files go?",
"what metadata applies to this file?") are answered by the source itself.

:class:`BulkImportSource` is the **extension point**, not a Strava switch. A
provider *subclasses* it (``modules.strava.bulk_import_service``,
``modules.garmin.bulk_import_service``), so the dependency runs one way, from
provider to activities, and adding another export format means adding a
subclass rather than another branch in here.
"""

import uuid
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.constants as activity_ingestion_constants


class WindowStoppedError(Exception):
    """Raised by an activity processor to end the window early, keeping what was already processed.

    For a provider that has dealt with the cause itself, such as unlinking an account whose token was
    rejected, so none of the activities that follow would succeed.
    """


#: Fetch a user's activities recorded in ``[window_start, window_end]``, storing
#: each through the ingestion seam and returning what it stored. Returns an empty
#: list (or ``None``) when the user has not linked this provider — an unlinked
#: integration is not an error.
#:
#: The fourth argument is called after each activity the window handled, so a
#: long window keeps its job alive; an error it raises (a lost claim) ends the
#: window and is not the provider's failure.
#:
#: Synchronous and session-less: it runs on a worker thread, and the provider
#: opens a short session per unit of work so no transaction is held open across
#: a network call.
FetchWindow = Callable[
    [uuid.UUID, datetime, datetime, Callable[[], None]],
    list[activity_schema.ActivityRead] | None,
]

#: The ids of users who have linked this provider, ascending, those greater than
#: ``after_id``, at most ``limit``. Lets the scheduler enqueue one refresh per
#: linked user instead of walking every user.
LinkedUserIds = Callable[[uuid.UUID | None, int], list[uuid.UUID]]


def apply_bulk_import_metadata(
    activity: activity_contracts.ActivityCore,
    activity_metadata: dict[str, Any],
) -> None:
    """Apply a bulk import's supplemental name and description to a parsed activity, in place.

    The metadata dict is the contract between a source's ``metadata_for`` and
    this function, so a provider subclass supplies richer values without needing
    its own applier. Anything the manifest supplies wins over what the file
    itself parsed to: an export's manifest generally carries the name the
    athlete actually curated, while the file holds whatever the device wrote. The
    manifest's gear is the import's own gear for the activity
    (:func:`bulk_import_gear_ids`), which ingestion resolves with the default gear.

    Args:
        activity: The parsed activity to enrich (mutated in place).
        activity_metadata: Metadata from the source's ``metadata_for``.
    """
    if activity_metadata.get("name"):
        activity.name = activity_metadata["name"]
    if activity_metadata.get("description"):
        activity.description = activity_metadata["description"]


def bulk_import_gear_ids(activity_metadata: dict[str, Any]) -> tuple[uuid.UUID, ...]:
    """Return the gear a bulk import's supplemental metadata names for an activity.

    Args:
        activity_metadata: Metadata from the source's ``metadata_for``.

    Returns:
        The gear the manifest names; empty when it names none.
    """
    gear_id = activity_metadata.get("gear_id")
    return (gear_id,) if gear_id else ()


@dataclass(frozen=True)
class UploadSource:
    """A file uploaded directly by the athlete through the API."""

    #: Optional override for the parsed activity's name.
    activity_name: str | None = None

    channel = activity_constants.SOURCE_CHANNEL_UPLOAD


@dataclass(frozen=True)
class LegGear:
    """The gear one leg of a Garmin multisport activity was recorded on.

    Attributes:
        gear_ids: Internal gear ids the Garmin sync resolved from the leg's synced gear.
        provider_gear_ids: The Garmin Connect gear UUIDs of the leg, in Garmin's order.
    """

    gear_ids: tuple[uuid.UUID, ...] = ()
    provider_gear_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class GarminSource:
    """A file downloaded by the Garmin Connect sync.

    Garmin activities carry a provider id, so they are deduplicated on that
    rather than on a file content hash.

    Attributes:
        activity_id: The Garmin Connect activity id the file was downloaded for.
        gear_ids: Internal gear ids the Garmin sync already resolved from the
            activity's synced gear, when the athlete has gear sync enabled.
            Resolved provider-side so ingestion never has to ask a provider
            module anything.
        provider_gear_ids: The Garmin Connect gear UUIDs of the activity, in Garmin's order, recorded on the activity.
        activity_name: Optional override for the parsed activity's name.
        leg_gear: For a multisport activity, the gear of each leg in leg order; empty for any other activity.
            A multisport activity's own ``gear_ids`` and ``provider_gear_ids`` are not spread over its legs.
    """

    activity_id: int
    gear_ids: tuple[uuid.UUID, ...] = ()
    provider_gear_ids: tuple[str, ...] = ()
    activity_name: str | None = None
    leg_gear: tuple[LegGear, ...] = ()

    channel = activity_constants.SOURCE_CHANNEL_GARMIN_SYNC


@dataclass(frozen=True)
class BulkImportSource:
    """A file from a bulk import of a folder the athlete dropped in.

    Also the base a provider export subclasses when its files come with a
    manifest, sidecar media, or duplicate listings to skip. The four hooks below
    are the only things such an export can change.

    Attributes:
        user_id: Owner of the import.
    """

    user_id: uuid.UUID | None = None

    channel = activity_constants.SOURCE_CHANNEL_BULK_IMPORT

    def metadata_for(self, file_base_name: str, activity: activity_contracts.ActivityCore) -> dict[str, Any]:
        """Build the supplemental metadata to apply to one activity of a file.

        Asked once per activity the file yields, or once for a multisport file, about its parent.

        Args:
            file_base_name: The original (pre-decompression) base filename, which
                is a manifest lookup key for the sources that have one.
            activity: The parsed activity, whose start a manifest can match it by.

        Returns:
            The metadata dict, empty when there is nothing to apply.
        """
        return {}

    def should_import(
        self,
        activity: activity_contracts.ActivityCore,
        activity_metadata: dict[str, Any],
        *,
        activities_in_file: int,
    ) -> bool:
        """Whether one activity parsed from a multi-activity file should be imported.

        Args:
            activity: The parsed activity under consideration.
            activity_metadata: Metadata from :meth:`metadata_for`.
            activities_in_file: How many activities the file yielded.

        Returns:
            ``True`` to import. A plain folder import has no manifest listing the
            same file once per activity, so nothing is a duplicate.
        """
        return True

    def apply_metadata(
        self,
        activity: activity_contracts.ActivityCore,
        activity_metadata: dict[str, Any],
    ) -> None:
        """Apply this import's supplemental metadata to a parsed activity, in place.

        Args:
            activity: The parsed activity to enrich, mutated in place.
            activity_metadata: Metadata from :meth:`metadata_for`.
        """
        apply_bulk_import_metadata(activity, activity_metadata)

    def import_side_artifacts(
        self,
        created_activities: list[activity_schema.ActivityRead],
        file_base_name: str,
        db: Session,
    ) -> None:
        """Import anything that travelled alongside the file rather than inside it.

        A plain folder import has no sidecar, so this is a no-op; a provider
        export overrides it. The pipeline calls it without knowing which kind of
        import it is running.

        Args:
            created_activities: Activities persisted from the file, in order.
            file_base_name: The file's original base name.
            db: Database session.
        """
        return None


#: Any of the three things that can feed the ingestion pipeline.
IngestionSource = UploadSource | GarminSource | BulkImportSource


#: Read one member of the archive being imported, by name, or ``None`` when it is
#: not in the archive. Lets a provider export reach its manifest and sidecar media
#: without knowing where the archive is stored.
ArchiveMemberReader = Callable[[str], bytes | None]


@dataclass(frozen=True)
class BulkImportFormat:
    """How one kind of bulk-import archive is laid out and interpreted.

    The generic format is built in. A provider whose export carries a manifest or
    sidecar media registers its own, so ingestion learns the layout without
    importing the provider.

    Attributes:
        name: Stable identifier, the ``import_source`` clients select.
        is_activity_member: Whether an archive member (``/``-separated path) is an
            activity file to import.
        is_export_member: Whether a file in the drop folder belongs to the export
            (activity files plus a manifest and sidecar media). Only these are
            packed and consumed; anything else in the folder is left alone.
        drop_directory: The directory a user places this export's files in for the
            server-side import, for a given user id.
        build_source: Builds the source applied to every file of one batch from
            ``(user_id, read_member, member_names)``, the names being every member of the archive, so a manifest
            whose name varies can be found. May raise a domain error when the archive is not a valid export of
            this format.
    """

    name: str
    is_activity_member: Callable[[str], bool]
    is_export_member: Callable[[str], bool]
    drop_directory: Callable[[uuid.UUID], str]
    build_source: Callable[[uuid.UUID, ArchiveMemberReader, Collection[str]], BulkImportSource]


@dataclass(frozen=True)
class BulkImportState:
    """What a batch needs to know about a bulk-import job before it starts.

    Attributes:
        user_id: Owner of the import.
        import_source: The format name.
        staged_key: Key of the staged archive, or ``None`` while it is still being
            assembled (or once the job is finished).
        cursor: Last member handled, or ``None`` at the start.
        files_total: Importable files in the archive.
        files_done: Files imported so far.
        files_failed: Files that could not be imported.
        created_at: When the import was requested.
        finished: Whether the job already reached a terminal state.
    """

    user_id: uuid.UUID
    import_source: str
    staged_key: str | None
    cursor: str | None
    files_total: int
    files_done: int
    files_failed: int
    created_at: datetime
    finished: bool


@dataclass(frozen=True)
class RangeRefreshEnd:
    """How a date-range provider refresh ended, as its job row recorded it.

    Attributes:
        user_id: The user who asked for the refresh.
        job_id: The job that ended.
        provider: The provider that was synced.
        start_date: First day of the range the user asked for.
        end_date: Last day of that range, inclusive.
        succeeded: Whether the refresh completed.
        error_code: The sanitized failure reason; ``None`` when it succeeded.
    """

    user_id: uuid.UUID
    job_id: uuid.UUID
    provider: str
    start_date: date
    end_date: date
    succeeded: bool
    error_code: str | None


@dataclass(frozen=True)
class OpenResumableJob:
    """One open job the startup resume can run again, with its keyset position.

    Attributes:
        id: The job identifier.
        kind: What the job does.
        staged_key: The blob the job works from, or None for a range refresh.
        created_at: When the job was created; with ``id`` it is the ``(created_at, id)`` keyset position.
    """

    id: uuid.UUID
    kind: activity_ingestion_constants.IngestionJobKind
    staged_key: str | None
    created_at: datetime
