"""What an activity file came from — the ingestion pipeline's source context.

Ingestion is one pipeline fed by three different callers. Each passes exactly
one of the source objects below, so an illegal combination of flags cannot be
expressed, and the questions the pipeline asks ("where do failed files go?",
"what metadata applies to this file?") are answered by the source itself.

:class:`BulkImportSource` is the **extension point**, not a Strava switch. A
provider *subclasses* it (``modules.integrations.strava.bulk_import_service``,
``modules.integrations.garmin.bulk_import_service``), so the dependency runs one way, from
provider to activities, and adding another export format means adding a
subclass rather than another branch in here.
"""

import uuid
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import NamedTuple

from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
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
#: A date-range sync passes the user's own calendar days: datetimes in the user's
#: time zone, so a provider that takes dates reads ``.date()`` and one that takes
#: instants uses them as they are.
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


@dataclass(frozen=True)
class BulkImportMetadata:
    """What a bulk import's manifest says about one activity, the contract between a source and the pipeline.

    A source's :meth:`BulkImportSource.metadata_for` builds it and the pipeline reads it, so a provider supplies
    richer values without its own applier. A field left at its default is not known; the default instance means
    nothing is known.

    Attributes:
        listed: Whether the source's manifest lists the activity at all.
        name: The activity's name, or ``None`` when the manifest gives none.
        description: The public description, or ``None``.
        private_notes: The owner-only notes, or ``None``.
        activity_type: The sport the manifest says, or ``None`` when it names none Endurain has. A source decides
            whether it replaces the type the file parsed to.
        workout_rpe: The perceived exertion on the scale Endurain stores, or ``None``.
        workout_feeling: The feeling on the scale Endurain stores, or ``None``.
        gear_ids: The gear the manifest names, resolved to the user's gear; empty when it names none.
        strava_activity_id: The Strava activity id as text, or ``None``.
        garmin_activity_id: The Garmin Connect activity id as text, or ``None``.
        match_start: The start the manifest lists the activity at, as an aware UTC instant, or ``None`` when it
            lists none or one that cannot be read.
    """

    listed: bool = False
    name: str | None = None
    description: str | None = None
    private_notes: str | None = None
    activity_type: activity_constants.ActivityType | None = None
    workout_rpe: int | None = None
    workout_feeling: int | None = None
    gear_ids: tuple[uuid.UUID, ...] = ()
    strava_activity_id: str | None = None
    garmin_activity_id: str | None = None
    match_start: datetime | None = None


@dataclass(frozen=True)
class FilelessActivity:
    """An activity a bulk import's manifest lists without a file, as its source builds it.

    Attributes:
        activity: The activity, from what the manifest says alone: no recording, so no streams or components.
        metadata: What the manifest says of it besides the fields of ``activity``: its Strava activity id and the
            gear it names, which the pipeline resolves and links.
    """

    activity: activity_contracts.ActivityCore
    metadata: BulkImportMetadata


@dataclass(frozen=True)
class GroupMetadata:
    """What a bulk import's manifest says about a multisport file: its parent and each of its legs.

    Attributes:
        parent: The metadata of the parent, the whole file.
        legs: The metadata of each leg, in leg order; the default instance for a leg the manifest says nothing of.
        unmatched: How many manifest rows the source found for this file and could not place on the parent or a leg.
    """

    parent: BulkImportMetadata
    legs: tuple[BulkImportMetadata, ...]
    unmatched: int = 0


def apply_bulk_import_metadata(
    activity: activity_contracts.ActivityCore,
    activity_metadata: BulkImportMetadata,
) -> None:
    """Apply a bulk import's supplemental name, texts and ratings to a parsed activity, in place.

    Anything the manifest supplies wins over what the file itself parsed to: an export's manifest generally
    carries the name the athlete actually curated, while the file holds whatever the device wrote. The exertion and
    the feeling are the athlete's own input wherever they are, so a file that records one keeps it. The manifest's
    gear is the import's own gear for the activity (:func:`bulk_import_gear_ids`), which ingestion resolves with
    the default gear. The type is left to the source, which knows what it means.

    Args:
        activity: The parsed activity to enrich (mutated in place).
        activity_metadata: Metadata from the source's ``metadata_for``.
    """
    if activity_metadata.name:
        activity.name = activity_metadata.name
    if activity_metadata.description:
        activity.description = activity_metadata.description
    if activity_metadata.private_notes:
        activity.private_notes = activity_metadata.private_notes
    if activity.workout_rpe is None:
        activity.workout_rpe = activity_metadata.workout_rpe
    if activity.workout_feeling is None:
        activity.workout_feeling = activity_metadata.workout_feeling


def bulk_import_gear_ids(activity_metadata: BulkImportMetadata) -> tuple[uuid.UUID, ...]:
    """Return the gear a bulk import's supplemental metadata names for an activity.

    Args:
        activity_metadata: Metadata from the source's ``metadata_for``.

    Returns:
        The gear the manifest names; empty when it names none.
    """
    return activity_metadata.gear_ids


@dataclass(frozen=True)
class UploadSource:
    """A file uploaded directly by the athlete through the API."""

    #: Optional override for the parsed activity's name.
    activity_name: str | None = None
    #: The app that sent the file, as the job recorded it.
    app: activity_contracts.SourceApp = field(default_factory=activity_contracts.SourceApp)

    channel = activity_constants.SOURCE_CHANNEL_UPLOAD


@dataclass(frozen=True)
class UploadWorkItem:
    """What the worker needs of an upload's job.

    Attributes:
        user_id: The uploader.
        staged_key: Storage key of the staged upload.
        app: The app that sent the file.
    """

    user_id: uuid.UUID
    staged_key: str
    app: activity_contracts.SourceApp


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
    manifest, sidecar media, or duplicate listings to skip. The hooks below
    are the only things such an export can change.

    Attributes:
        user_id: Owner of the import.
        job_id: The bulk import's job, on which each activity it touches is recorded; ``None`` records nothing.
    """

    user_id: uuid.UUID | None = None
    job_id: uuid.UUID | None = None

    channel = activity_constants.SOURCE_CHANNEL_BULK_IMPORT

    def metadata_for(self, file_base_name: str, activity: activity_contracts.ActivityCore) -> BulkImportMetadata:
        """Build the supplemental metadata to apply to one activity of a file.

        Asked once per activity the file yields, or once for a multisport file, about its parent.

        Args:
            file_base_name: The original (pre-decompression) base filename, which
                is a manifest lookup key for the sources that have one.
            activity: The parsed activity, whose start a manifest can match it by.

        Returns:
            The metadata, the default (nothing known) when there is nothing to apply.
        """
        return BulkImportMetadata()

    def group_metadata(
        self,
        file_base_name: str,
        parent: activity_contracts.ActivityCore,
        legs: Sequence[activity_contracts.ActivityCore],
        content_hash: str,
    ) -> GroupMetadata:
        """Build the supplemental metadata of a multisport file: its parent and each of its legs.

        Asked once per copy of the file. A source whose manifest lists a leg as an activity of its own overrides it
        to give each leg its row; every copy of the file must come to the same answer, whichever one is imported.

        Args:
            file_base_name: The original (pre-decompression) base filename.
            parent: The parsed multisport activity.
            legs: Its legs, in leg order.
            content_hash: The SHA-256 of the decompressed file, which identifies the file whatever it is named.

        Returns:
            The metadata of the parent and of every leg; by default the parent's from :meth:`metadata_for`, and
            nothing known of the legs.
        """
        return GroupMetadata(parent=self.metadata_for(file_base_name, parent), legs=(BulkImportMetadata(),) * len(legs))

    def should_import(
        self,
        activity: activity_contracts.ActivityCore,
        activity_metadata: BulkImportMetadata,
        *,
        activities_in_file: int,
    ) -> bool:
        """Whether one activity parsed from a multi-activity file should be imported.

        Not asked about a multisport file, whose copies all go to ingestion, which keeps the group once.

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
        activity_metadata: BulkImportMetadata,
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
        import it is running. It is also asked about an activity of :meth:`fileless_entries`, with the entry's id in
        place of the file's name.

        Args:
            created_activities: Activities persisted from the file, in order.
            file_base_name: The file's original base name, or the id of the entry.
            db: Database session.
        """
        return None

    def finish(self, db: Session) -> None:
        """Stage what the export changes for the activities to come, once all of its own are imported.

        Runs in the transaction that completes the job, so a retry of the last batch may run it again.

        Args:
            db: Database session; the caller commits.
        """
        return

    def fileless_entries(self) -> list[str]:
        """List the activities the manifest lists that have no file in the archive.

        The job imports them after the archive's files, in the order returned, and resumes from the last one it
        handled, so the ids must be stable for one archive and sorted. An id is never the name of an archive member.

        Returns:
            The ids of the entries, sorted; none by default, as a plain folder import has no manifest.
        """
        return []

    def build_fileless_activity(self, entry_id: str, timezone: str | None) -> FilelessActivity:
        """Build the activity one of :meth:`fileless_entries` lists.

        Args:
            entry_id: The id of the entry.
            timezone: The importing user's timezone, the activity's for want of a position.

        Returns:
            The activity and what the manifest says of it besides.

        Raises:
            NotFoundError: When the source lists no such entry.
            InvalidInputError: When the entry lacks what an activity needs, or has it invalid.
        """
        raise core_exceptions.NotFoundError(f"The import lists no activity {entry_id}")


#: Any of the three things that can feed the ingestion pipeline.
IngestionSource = UploadSource | GarminSource | BulkImportSource


#: Read one member of the archive being imported, by ``(name, max_bytes)``, or ``None`` when it is
#: not in the archive. Lets a provider export reach its manifest and sidecar media
#: without knowing where the archive is stored. The caller names the most it will accept; a member that
#: inflates beyond it (or beyond the reader's own ceiling) raises ``PayloadTooLargeError`` without being
#: read whole.
ArchiveMemberReader = Callable[[str, int], bytes | None]


@dataclass(frozen=True)
class ImportedGear:
    """What importing an export's gear did.

    Attributes:
        gear_ids: The gear created.
        gear_skipped: Rows of the gear files that created no gear.
        component_ids: The gear components created.
        components_skipped: Rows of the components file that created no component.
    """

    gear_ids: Sequence[uuid.UUID]
    gear_skipped: int
    component_ids: Sequence[uuid.UUID] = ()
    components_skipped: int = 0


@dataclass(frozen=True)
class ImportedHealth:
    """What importing one kind of an export's health records did.

    Attributes:
        kind: The kind of record.
        created: The records created, one per day.
        updated: The records the user had from the same source that gained a value they lacked.
        unchanged: How many days the user had already, with nothing to add.
        skipped: Entries of the export whose values cannot be stored.
        files_failed: Files of the export that could not be read.
    """

    kind: activity_ingestion_constants.ImportItemKind
    created: Sequence[uuid.UUID]
    updated: Sequence[uuid.UUID]
    unchanged: int
    skipped: int
    files_failed: int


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
        check_layout: Checks every member name of an archive (or file name of a drop folder, relative to it) before
            a job is created, and raises an ``InvalidInputError`` subclass saying what is wrong with the layout. Runs
            when the request is accepted, so the user is told at once instead of by a failed job. ``None`` checks
            nothing.
        entries_without_files: Whether the format's manifest can list activities without a file (see
            :meth:`BulkImportSource.fileless_entries`), so an archive or folder that passes ``check_layout`` is
            accepted with no activity file, its job counting the manifest's entries. Only for a format whose
            ``check_layout`` confirms the manifest, as the request does not read it.
        nested_archives: Which ZIPs inside the archive hold members of the export, as patterns
            :func:`core.file_uploads.is_opened_archive` reads. Each one's files are members of the archive, named by
            the ZIP's path and their own; a ZIP no pattern names stays closed, and so does one inside an opened ZIP.
            The upload check inspects the same ones.
        import_gear: Imports the gear the export lists, from ``(user_id, read_member, member_names, db)``, before
            the job builds its source, so the activities can be linked to it. It stages the gear and the audit rows
            of that import in the session it is given and never commits. Raises an ``InvalidInputError`` (or a
            subclass) or ``PayloadTooLargeError`` when a gear file cannot be read. ``None`` for a format whose
            export holds no gear.
        import_health: Imports the health records the export holds, from ``(user_id, read_member, member_names, db)``,
            once every activity is imported, and returns one result per kind the export has files of. It stages the
            records in the session it is given and never commits, and reports a file it cannot read instead of
            raising. ``None`` for a format whose export holds none.
        is_health_member: Whether an archive member is one of the files ``import_health`` reads. An archive or folder
            that holds one is accepted with no activity in it. Set together with ``import_health``.
    """

    name: str
    is_activity_member: Callable[[str], bool]
    is_export_member: Callable[[str], bool]
    drop_directory: Callable[[uuid.UUID], str]
    build_source: Callable[[uuid.UUID, ArchiveMemberReader, Collection[str]], BulkImportSource]
    check_layout: Callable[[Collection[str]], None] | None = None
    entries_without_files: bool = False
    nested_archives: tuple[str, ...] = ()
    import_gear: Callable[[uuid.UUID, ArchiveMemberReader, Collection[str], Session], ImportedGear] | None = None
    import_health: (
        Callable[[uuid.UUID, ArchiveMemberReader, Collection[str], Session], Sequence[ImportedHealth]] | None
    ) = None
    is_health_member: Callable[[str], bool] | None = None


@dataclass(frozen=True)
class StoredFile:
    """What storing one activity file left behind.

    Attributes:
        activities: The top-level activities of the file: a multisport file's parent rather than its legs, the
            activity an already stored recording matched, or empty when the source skipped every activity in it.
        added: Whether the file added anything to the owner's data: an activity was stored, a multisport activity
            regrouped stored efforts, or a better source recomputed a stored activity. ``False`` when everything
            the file holds was already stored (the activity existed or only gained this source) or was skipped.
        unmatched_rows: How many manifest rows of the file's group the source could not place on a leg.
    """

    activities: list[activity_schema.ActivityRead]
    added: bool
    unmatched_rows: int = 0


@dataclass(frozen=True)
class FailedFile:
    """A file, or an activity an export lists without a file, that a bulk import could not import.

    Attributes:
        name: The file's base name, or the id of the file-less entry.
        reason: Why it failed; ``None`` for a failure recorded before reasons were.
    """

    name: str
    reason: activity_ingestion_constants.FailedFileReason | None


@dataclass(frozen=True)
class BulkImportState:
    """What a batch needs to know about a bulk-import job before it starts.

    Attributes:
        user_id: Owner of the import.
        import_source: The format name.
        staged_key: Key of the staged archive, or ``None`` while it is still being
            assembled (or once the job is finished).
        cursor: Last member handled, or ``None`` at the start.
        files_total: Importable files in the archive. The first batch corrects what the request counted: it leaves out
            the files that are not activities and adds the manifest's entries without a file.
        files_done: Files and file-less entries handled without error so far, those that added nothing included.
        files_failed: Files that could not be imported.
        files_skipped: Of ``files_done``, the files that added nothing because everything they hold was already
            stored.
        rows_unmatched: Manifest rows of multisport groups that could not be placed on a leg.
        files_left_out: Files with an activity file's name that hold no activity, which ``files_total`` does not
            count; ``None`` until the first batch has looked.
        gear_created: Gear the job's gear step created; ``None`` until the step has run, and for a format that
            imports no gear. The three counts below are ``None`` under the same conditions.
        gear_skipped: Rows of the export's gear files that created no gear.
        components_created: Gear components the step created.
        components_skipped: Rows of the export's components file that created no component.
        health_imported: Whether the job's health step has run.
        failed_files: The failed files and file-less entries, in the order they failed, at most the first
            ``bulk_import_service`` keeps.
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
    files_skipped: int
    rows_unmatched: int
    files_left_out: int | None
    gear_created: int | None
    gear_skipped: int | None
    components_created: int | None
    components_skipped: int | None
    health_imported: bool
    failed_files: list[FailedFile]
    created_at: datetime
    finished: bool


@dataclass(frozen=True)
class LastFolderImport:
    """When a user's server folder was last imported, and whether that failed as a whole.

    Attributes:
        created_at: When the import was requested.
        failed: Whether it failed as a whole.
    """

    created_at: datetime
    failed: bool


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


class ImportItem(NamedTuple):
    """A stored item of a bulk import; one of the six ids is set.

    Attributes:
        outcome: What the import did to it.
        activity_id: The activity.
        gear_id: The gear.
        component_id: The gear component.
        health_steps_id: The steps record.
        health_weight_id: The weight record.
        health_sleep_id: The sleep record.
        in_other_import: Whether another bulk import touched the same activity or health record.
    """

    outcome: activity_ingestion_constants.ImportItemOutcome
    activity_id: uuid.UUID | None
    gear_id: uuid.UUID | None
    component_id: uuid.UUID | None
    health_steps_id: uuid.UUID | None
    health_weight_id: uuid.UUID | None
    health_sleep_id: uuid.UUID | None
    in_other_import: bool


class ImportItemCounts(NamedTuple):
    """How many items of each kind.

    Attributes:
        activities: Activities, a multisport activity counting once.
        gear: Gear.
        components: Gear components.
        health_records: Steps, weight and sleep records.
    """

    activities: int = 0
    gear: int = 0
    components: int = 0
    health_records: int = 0
