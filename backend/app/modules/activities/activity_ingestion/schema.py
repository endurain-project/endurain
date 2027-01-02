"""Pydantic schemas for the activity ingestion job surface."""

import uuid
from datetime import date as datetime_date
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

import core.job_status as core_job_status
import core.types as core_types
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.constants as activity_ingestion_constants


class FailedFileRead(BaseModel):
    """A file, or an activity an export lists without a file, that a bulk import could not import.

    Attributes:
        name: The file's base name, or the id of the activity.
        reason: Why it failed.
    """

    name: str
    reason: activity_ingestion_constants.FailedFileReason | None = Field(
        description="Why the file failed; null for an import that recorded no reasons"
    )


class ImportedHealthRead(BaseModel):
    """What a bulk import did with one kind of an export's health records, of which a day has one.

    Attributes:
        kind: The kind of record.
        created: Days that got a record.
        updated: Days that had one from the same source, which gained a value it lacked.
        unchanged: Days that had one with nothing to add.
        skipped: Entries of the export whose values cannot be stored.
        files_failed: Files of the export that could not be read.
    """

    kind: Literal[
        activity_ingestion_constants.ImportItemKind.STEPS,
        activity_ingestion_constants.ImportItemKind.WEIGHT,
        activity_ingestion_constants.ImportItemKind.SLEEP,
    ] = Field(..., description="Kind of health record")
    created: int = Field(..., description="Count of days that got a record")
    updated: int = Field(
        ..., description="Count of days whose record from the same data source gained a value it did not have"
    )
    unchanged: int = Field(..., description="Count of days whose record had nothing to add")
    skipped: int = Field(..., description="Count of entries of the export whose values cannot be stored")
    files_failed: int = Field(..., description="Count of files of the export that could not be read")


class _TrimBounds:
    """A pair of bounds naming a stretch of a recording, which is what a trim keeps and a preview asks about.

    Bounds are measured from the instant the recording began, the same clock the chart's own axis runs on before any
    trim, and a chart drawn from a trimmed activity runs from the first sample it kept. Mixed into the models that
    carry the pair, which state how strictly their transport delivers a bound.
    """

    trim_start_ms: int | None
    trim_end_ms: int | None

    @property
    def window_ms(self) -> tuple[int, int] | None:
        """Return the pair of bounds as one window, or ``None`` when the recording is to be kept whole."""
        if self.trim_start_ms is None or self.trim_end_ms is None:
            return None
        return self.trim_start_ms, self.trim_end_ms

    @model_validator(mode="after")
    def _both_bounds_or_neither(self) -> Self:
        """Require a pair of bounds, since one of them alone names no stretch.

        Raises:
            ValueError: When only one bound is set, or the pair is given backwards.
        """
        if (self.trim_start_ms is None) != (self.trim_end_ms is None):
            raise ValueError("trim_start_ms and trim_end_ms are set together or not at all")
        if self.trim_start_ms is not None and self.trim_end_ms is not None and self.trim_end_ms < self.trim_start_ms:
            raise ValueError("trim_end_ms must not come before trim_start_ms")
        return self


class TrimActivity(_TrimBounds, BaseModel):
    """Which stretch of a recording an activity keeps.

    Nothing is cut out of the activity: every sample stays stored and the window says which ones the activity is made
    of from then on.

    Attributes:
        trim_start_ms: Offset of the first sample to keep, in milliseconds from the recording's start; null together
            with ``trim_end_ms`` to hand back the whole recording.
        trim_end_ms: Offset of the last sample to keep, in milliseconds from the recording's start; null together with
            ``trim_start_ms`` to hand back the whole recording.
    """

    trim_start_ms: StrictInt | None = Field(
        default=None, ge=0, description="First sample to keep, in milliseconds from the recording's start"
    )
    trim_end_ms: StrictInt | None = Field(
        default=None, ge=0, description="Last sample to keep, in milliseconds from the recording's start"
    )


class TrimPreviewQuery(_TrimBounds, BaseModel):
    """The bounds a client asks a preview of, sent as query parameters rather than as the body of a trim.

    A query parameter arrives as text whatever number it names, so a bound is read as a number here where a trim's
    body demands one; the both-or-neither and ordering checks are the trim's, and anything else a bound is answered
    the same `422` a malformed request is answered anywhere else.

    Attributes:
        trim_start_ms: Offset of the first sample to keep, in milliseconds from the recording's start.
        trim_end_ms: Offset of the last sample to keep, in milliseconds from the recording's start.
    """

    trim_start_ms: int | None = Field(
        default=None, ge=0, description="First sample to keep, in milliseconds from the recording's start"
    )
    trim_end_ms: int | None = Field(
        default=None, ge=0, description="Last sample to keep, in milliseconds from the recording's start"
    )


class TrimPreview(BaseModel):
    """What an activity would say about itself if it kept a stretch of its recording.

    Every value is the one the trim would store, computed the way an imported activity's are: from the samples the
    stretch holds. Calories are the estimate the trim would settle, since no sum of samples says what a device claimed
    it burned. Nothing is stored and no version moves, so a client may ask as often as it likes.

    Attributes:
        distance: Total distance in metres.
        total_elapsed_time: Wall-clock seconds from the first kept sample to the last.
        total_timer_time: Timed seconds of the kept stretch.
        pace: Average pace in seconds per metre.
        average_speed: Average speed in metres per second.
        max_speed: Highest speed in metres per second.
        elevation_gain: Metres climbed.
        elevation_loss: Metres descended.
        average_hr: Average heart rate in bpm.
        max_hr: Highest heart rate in bpm.
        average_power: Average power in watts.
        max_power: Highest power in watts.
        normalized_power: Normalised power in watts.
        average_cadence: Average cadence in the device's unit.
        max_cadence: Highest cadence in the device's unit.
        total_cycles: Cycles the kept samples counted.
        calories: Kilocalories the stretch would be given.
        calories_method: How those calories were arrived at.
    """

    distance: int = Field(description="Total distance in meters")
    total_elapsed_time: float | None = Field(default=None, description="Wall-clock seconds of the kept stretch")
    total_timer_time: float | None = Field(default=None, description="Timed seconds of the kept stretch")
    pace: float | None = Field(default=None, description="Average pace in seconds per meter")
    average_speed: float | None = Field(default=None, description="Average speed in meters per second")
    max_speed: float | None = Field(default=None, description="Highest speed in meters per second")
    elevation_gain: int | None = Field(default=None, description="Meters climbed")
    elevation_loss: int | None = Field(default=None, description="Meters descended")
    average_hr: int | None = Field(default=None, description="Average heart rate in beats per minute")
    max_hr: int | None = Field(default=None, description="Highest heart rate in beats per minute")
    average_power: int | None = Field(default=None, description="Average power in watts")
    max_power: int | None = Field(default=None, description="Highest power in watts")
    normalized_power: int | None = Field(default=None, description="Normalized power in watts")
    average_cadence: int | None = Field(default=None, description="Average cadence in the device's unit")
    max_cadence: int | None = Field(default=None, description="Highest cadence in the device's unit")
    total_cycles: int | None = Field(default=None, description="Cycles the kept samples counted")
    calories: int | None = Field(default=None, description="Kilocalories the kept stretch would be given")
    calories_method: activity_schema.StoredCaloriesMethod | None = Field(
        default=None, description="How the previewed calories were arrived at"
    )


class ActivityIngestionJobRead(core_job_status.JobStatus):
    """An accepted ingestion request and the current state of its import.

    One shape for all kinds, so a client has a single thing to poll: an upload, a
    bulk-import file and a provider refresh differ in how the activities are
    obtained, not in what the caller needs to know about progress.

    Attributes:
        id: Job identifier, returned by the route that accepted the request.
        kind: Whether this job imports an upload, imports one dropped
            bulk-import file, or syncs from providers.
        filename: Original client filename; only set for uploads and
            bulk-import files.
        import_source: For a bulk import, the archive format it reads.
        files_total: For a bulk import, importable files in its archive. Can change until the import has read the
            archive, and is ``None`` before that when the files are in ZIPs inside it.
        files_done: For a bulk import, files handled without error so far, those that added nothing included.
        files_failed: For a bulk import, files that could not be imported. A
            finished import with failures still ends ``succeeded``.
        files_skipped: For a bulk import, of ``files_done`` the files that added nothing because everything they
            hold was already stored.
        rows_unmatched: For a bulk import, the manifest rows of multisport groups that could not be placed on a leg,
            so that leg took nothing from the manifest.
        files_left_out: For a bulk import, files of its archive that hold no activity (a watch's daily monitoring or
            sleep files, for example) and were left out; ``files_total`` does not count them. ``None`` until the
            import has looked, and for any other job.
        gear_created: For a bulk import of an export that holds gear, the gear imported before the activities;
            ``None`` until that step has run, and for any other job. The three counts below are ``None`` under the
            same conditions.
        gear_skipped: The rows of the export's gear files that created no gear.
        components_created: The gear components imported.
        components_skipped: The rows of the export's components file that created no component.
        health_records: For a bulk import of an export that holds health records, what it did with each kind, once the
            activities are imported.
        failed_files: For a bulk import, the files that failed and why, in the order they failed; only the first 100
            are listed, so ``files_failed`` can be larger.
        provider: The one provider a refresh syncs; ``None`` when it syncs every
            linked provider.
        window_start: Start of the range a date-range refresh syncs; ``None`` for a refresh of the last day and
            for any other kind.
        window_end: End of that range; ``None`` under the same conditions.
        status: Current lifecycle state. A refresh waiting for a provider's rate limit to clear is ``queued``
            with ``retry_after`` set.
        retry_after: When a deferred refresh runs again.
        error_code: Sanitized failure reason when ``status`` is ``failed``; ``too_many_requests`` when a refresh kept
            meeting a provider's rate limit without progress and was given up.
        activity_ids: Ids created by the import once it completes.
        created_at: When the request was accepted.
        updated_at: When the job last changed state.
        finished_at: When the job reached a terminal state.
    """

    id: uuid.UUID
    kind: activity_ingestion_constants.JobKindName
    filename: str | None = None
    import_source: str | None = None
    files_total: int | None = None
    files_done: int | None = None
    files_failed: int | None = None
    files_skipped: int | None = Field(
        default=None, description="Count of files, of files_done, that added nothing because it was already stored"
    )
    rows_unmatched: int | None = Field(
        default=None,
        description="Count of manifest rows of multisport groups that could not be placed on a leg of the group",
    )
    files_left_out: int | None = Field(
        default=None,
        description="Count of files left out because they hold no activity, not in files_total; null until looked at",
    )
    gear_created: int | None = Field(
        default=None,
        description="Count of gear created from the export's gear files; null until imported and for other jobs",
    )
    gear_skipped: int | None = Field(
        default=None,
        description="Count of rows of the export's gear files that created no gear; null like gear_created",
    )
    components_created: int | None = Field(
        default=None,
        description="Count of gear components created from the export's components file; null like gear_created",
    )
    components_skipped: int | None = Field(
        default=None,
        description="Count of rows of the export's components file that created no component; null like gear_created",
    )
    health_records: list[ImportedHealthRead] | None = Field(
        default=None,
        description=(
            "What the import did with each kind of health record its export has files of; null until the activities "
            "are imported and for other jobs"
        ),
    )
    failed_files: list[FailedFileRead] | None = None
    provider: str | None = None
    window_start: datetime | None = Field(
        default=None, description="The range a refresh syncs; null for a refresh of the last day"
    )
    window_end: datetime | None = Field(
        default=None, description="The range a refresh syncs; null for a refresh of the last day"
    )
    error_code: activity_ingestion_constants.IngestionJobErrorCode | None = None
    retry_after: datetime | None = None
    activity_ids: list[uuid.UUID] = Field(default=[])
    created_at: datetime
    updated_at: datetime


class ManualActivityCreate(BaseModel):
    """An activity the athlete enters by hand, with no recording.

    The server derives the end time, the average speed and the pace from the start, the duration and the distance, and
    takes the privacy flags from the owner's defaults. Unknown and server-owned fields are rejected.

    Attributes:
        name: Activity name.
        activity_type: The sport type; not multisport, which is its legs.
        start_time: When the activity started, with an offset.
        timezone: The IANA timezone the athlete was in, in which clients show the start time.
        duration_seconds: How long the activity lasted, in seconds; at most one week.
        distance: Total distance in meters; ``0`` for an activity with none.
        elevation_gain: Total elevation gain in meters.
        calories: Energy burned in kilocalories; estimated from the sport when omitted.
        workout_rpe: Rate of perceived exertion, from 10 to 100.
        workout_feeling: Subjective feeling, from 0 to 100.
        description: Public activity description.
        private_notes: Private notes, visible to the owner only.
        visibility: Who may see the activity; the owner's default when omitted.
        gear_ids: The gear the activity was done with; the owner's default gear for the sport when omitted.
    """

    model_config = ConfigDict(extra="forbid")

    name: activity_schema.ActivityName
    activity_type: activity_constants.ActivityType
    start_time: core_types.RecordInstant
    timezone: core_types.IanaTimezone
    duration_seconds: int = Field(
        ge=1,
        le=int(activity_constants.EFFORT_LOOKBACK.total_seconds()),
        description="How long the activity lasted, in seconds; at most one week",
    )
    distance: int = Field(
        default=0,
        ge=0,
        le=activity_constants.MAX_WHOLE,
        description="Total distance in meters; 0 for an activity with none",
    )
    elevation_gain: int | None = Field(
        default=None, ge=0, le=activity_constants.MAX_WHOLE, description="Total elevation gain in meters"
    )
    calories: int | None = Field(
        default=None,
        ge=0,
        le=activity_constants.MAX_WHOLE,
        description="Energy burned in kilocalories; estimated from the sport when omitted",
    )
    workout_rpe: int | None = Field(
        default=None, ge=10, le=100, description="Rate of perceived exertion score from 10 to 100"
    )
    workout_feeling: int | None = Field(
        default=None, ge=0, le=100, description="Subjective feeling score from 0 to 100"
    )
    description: activity_schema.LongText | None = None
    private_notes: activity_schema.LongText | None = None
    visibility: activity_constants.ActivityVisibility | None = None
    gear_ids: list[uuid.UUID] | None = Field(default=None, max_length=activity_constants.MAX_GEARS_PER_ACTIVITY)

    @field_validator("activity_type")
    @classmethod
    def _refuse_multisport(cls, value: activity_constants.ActivityType) -> activity_constants.ActivityType:
        """Refuse the multisport type, which the server gives an activity that has legs.

        Args:
            value: The requested type.

        Returns:
            The type, unchanged.

        Raises:
            ValueError: When the type is multisport.
        """
        if value is activity_constants.ActivityType.MULTISPORT:
            raise ValueError("The multisport type cannot be entered by hand")
        return value


class ManualActivityRead(activity_schema.ActivityRead):
    """The activity a manual entry created, as the create answers it.

    The same as :class:`~modules.activities.activity.schema.ActivityRead`, with the bounds a new manual activity
    has: its one ``manual`` source, no photo and no Garmin gear. They bound the response the replay of an
    ``Idempotency-Key`` stores.

    Attributes:
        media: Always empty: a new activity has no photo.
        sources: The activity's one manual source.
        garminconnect_gear_ids: Always empty: a manual entry has no Garmin gear.
    """

    media: list[activity_schema.ActivityMediaEmbedded] = Field(
        default_factory=list, max_length=0, description="Always empty: a new activity has no photo"
    )
    sources: list[activity_schema.ActivitySourceRead] = Field(
        default_factory=list, max_length=1, description="The activity's one manual source"
    )
    garminconnect_gear_ids: list[str] = Field(
        default_factory=list, max_length=0, description="Always empty: a manual entry has no Garmin gear"
    )


class BulkImportItemCounts(BaseModel):
    """How many activities, gear, gear components and health records.

    Attributes:
        activities: Activities; a multisport activity counts once.
        gear: Gear.
        components: Gear components.
        health_records: Steps, weight and sleep records.
    """

    activities: int = Field(..., description="Count of activities; a multisport activity counts once")
    gear: int = Field(..., description="Count of gear")
    components: int = Field(..., description="Count of gear components")
    health_records: int = Field(..., description="Count of steps, weight and sleep records")


class BulkImportRead(BaseModel):
    """What is left of a bulk import, and what undoing it would do.

    Attributes:
        id: The import's job.
        total: What the import created or added to, and still exists.
        undo_deletes: What an undo would delete.
        undo_keeps: What an undo would leave.
        undo_deletes_changed: How many of the activities an undo would delete were changed since the import.
        undo_until: When the import can no longer be undone.
    """

    id: uuid.UUID = Field(..., description="The import's job identifier")
    total: BulkImportItemCounts = Field(..., description="What the import created or added to and still exists")
    undo_deletes: BulkImportItemCounts = Field(..., description="What an undo would delete")
    undo_keeps: BulkImportItemCounts = Field(..., description="What an undo would leave")
    undo_deletes_changed: int = Field(
        ..., description="Count of the activities an undo would delete that were changed since the import"
    )
    undo_until: datetime | None = Field(
        ...,
        description="When the import can no longer be undone; null while it runs and when job history is kept forever",
    )


class BulkImportItemRead(BaseModel):
    """One activity, gear, gear component or health record a bulk import created or added to.

    Attributes:
        kind: What the item is.
        id: The id of the activity, gear, component or health record.
        name: Its name; a health record has none.
        activity_type: The sport of an activity.
        start_time: When an activity started.
        date: The day of a health record.
        outcome: What the import did.
        changed: Whether an activity was changed since it was imported.
        kept_reason: Why an undo would leave the item.
    """

    kind: activity_ingestion_constants.ImportItemKind = Field(..., description="What the item is")
    id: uuid.UUID = Field(..., description="Identifier of the activity, gear, component or health record")
    name: str | None = Field(
        ...,
        description="Name of the activity or gear, or brand and model of the component; null for a health record",
    )
    activity_type: activity_constants.ActivityType | None = Field(
        default=None, description="Sport of an activity; null for any other item"
    )
    start_time: datetime | None = Field(default=None, description="When an activity started; null for any other item")
    date: datetime_date | None = Field(default=None, description="Day of a health record; null for any other item")
    outcome: activity_ingestion_constants.ImportItemOutcome = Field(
        ...,
        description=(
            "What the import did: `created` the item, `attached` its file to a stored activity or its values to a "
            "stored health record that lacked them, `replaced` a stored "
            "activity's data with a better recording, or `regrouped` stored activities under a multisport one"
        ),
    )
    changed: bool = Field(default=False, description="Whether an activity was changed since it was stored")
    kept_reason: activity_ingestion_constants.ImportItemKeptReason | None = Field(
        default=None, description="Why an undo would leave the item; null when it would delete it"
    )


class BulkImportUndoStatus(core_job_status.JobStatusOpenFailure):
    """Where a queued undo of a bulk import is.

    Attributes:
        kind: What the job does.
        bulk_import_id: The bulk import being undone.
        deleted: What is deleted so far.
    """

    kind: Literal["activity_bulk_import_undo"]
    bulk_import_id: uuid.UUID = Field(..., description="Job identifier of the bulk import being undone")
    deleted: BulkImportItemCounts = Field(..., description="What the undo has deleted so far")
