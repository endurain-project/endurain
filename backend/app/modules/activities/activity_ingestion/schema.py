"""Pydantic schemas for the activity ingestion job surface."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

import core.job_status as core_job_status
import core.types as core_types
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.constants as activity_ingestion_constants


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
        failed_files: For a bulk import, base names of the files that failed, in the order they failed; only the
            first 100 are named, so ``files_failed`` can be larger.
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
    failed_files: list[str] | None = None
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
