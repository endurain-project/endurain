"""Internal activity contracts: the ingestion seam and the CRUD read projections.

Separate from ``schema.py`` (which holds the API request/response payloads)
because these are **inter-module interfaces**, not HTTP shapes:

* **The ingestion contract** — :class:`ActivityCore`, :class:`ImportSource`,
  :class:`ParsedActivity`. Every ingestion source (the
  file parsers, Strava, Garmin, profile imports) builds this shape, and
  :func:`~modules.activities.activity.ingestion_service.store_parsed_activity`
  persists it without knowing where it came from. This is the seam that makes
  parsing irrelevant to the activities core.
* **CRUD read projections** — the ``*Ref`` dataclasses. Lightweight views CRUD
  hands to a consumer that needs a couple of columns, so an ORM row never leaves
  the persistence layer.

Neither group is ever serialized to a client, so keeping them out of
``schema.py`` also keeps the generated OpenAPI free of internal shapes.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import NamedTuple

from pydantic import BaseModel, Field, field_validator, model_validator

import core.timezone as core_timezone
import core.types as core_types
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
import modules.auth.client_apps.contracts as client_apps_contracts


@dataclass(frozen=True)
class ActivityTypeTotals:
    """What the activities of one activity type add up to over a timeframe.

    Summed by the database, so the per-sport stats never load the activities.

    Attributes:
        activity_type: The activity type the totals are for.
        distance: Sum of their distance, in meters.
        time: Sum of their active (timer) time, in seconds.
        calories: Sum of their calories; activities without a value count as zero.
    """

    activity_type: int
    distance: float = 0
    time: float = 0
    calories: float = 0


@dataclass(frozen=True)
class ActivityTotals:
    """What a set of activities adds up to.

    Summed by the database, so a reader that only needs totals (goal progress) never loads the rows.

    Attributes:
        count: How many activities matched.
        calories: Sum of their calories; activities without a value count as zero.
        distance: Sum of their distance, in meters.
        elevation_gain: Sum of their elevation gain, in meters.
        elapsed_time: Sum of their elapsed time, in seconds.
    """

    count: int = 0
    calories: float = 0
    distance: float = 0
    elevation_gain: float = 0
    elapsed_time: float = 0


class TotalMeasure(StrEnum):
    """What a total adds up of each activity."""

    ACTIVITIES = "activities"
    CALORIES = "calories"
    DISTANCE = "distance"
    ELEVATION_GAIN = "elevation_gain"
    ELAPSED_TIME = "elapsed_time"


@dataclass(frozen=True)
class TotalTarget:
    """A total to reach with a user's activities of some types in a range of days.

    Attributes:
        user_id: The user.
        activity_types: The stored types that count.
        measure: What is added up.
        start_date: The first day, in each activity's own timezone.
        end_date: The last day.
        value: The total to reach, above zero; meters, seconds, kilocalories or a number of activities.
    """

    user_id: uuid.UUID
    activity_types: tuple[int, ...]
    measure: TotalMeasure
    start_date: date
    end_date: date
    value: int


@dataclass(frozen=True)
class CountedActivity:
    """An activity that totals count: a stand-alone one or a leg, with the day it counts on.

    Attributes:
        activity_id: The activity.
        parent_activity_id: The multisport activity it is a leg of, or ``None``.
        user_id: Its owner.
        activity_type: Its stored type.
        local_date: The day it started on, in its own timezone.
    """

    activity_id: uuid.UUID
    parent_activity_id: uuid.UUID | None
    user_id: uuid.UUID
    activity_type: int
    local_date: date


@dataclass(frozen=True)
class ActiveWeek:
    """How active a user was in a week.

    Attributes:
        week_start: The first day of the week.
        active_day_count: The days of the week with at least one activity, 1 to 7.
        activity_count: The activities of the week, a multisport activity and its legs counted as one.
    """

    week_start: date
    active_day_count: int
    activity_count: int


@dataclass(frozen=True)
class ActiveDay:
    """What a user did on a day with at least one activity.

    Attributes:
        local_date: The day, in the timezone of the activities that started on it.
        activity_count: The activities of the day, a multisport activity and its legs counted as one.
        activity_type: The type of the latest one; of a multisport activity its own, unless only legs of it count.
    """

    local_date: date
    activity_count: int
    activity_type: activity_constants.ActivityType


@dataclass(frozen=True)
class UserProfileActivitySummary:
    """Activity aggregates displayed on a user's profile.

    Attributes:
        week_stats: Visible per-sport totals for the current week.
        month_stats: Visible per-sport totals for the current month.
        month_activity_count: Visible activity count for the current month.
    """

    week_stats: activity_schema.ActivityStatsRead
    month_stats: activity_schema.ActivityStatsRead
    month_activity_count: int


@dataclass(frozen=True)
class CaloriesInputs:
    """What estimating a stand-alone activity's or a leg's calories reads of it.

    Attributes:
        id: The activity's ID.
        activity_type: Its type.
        local_date: The day it started on, in its own timezone.
        active_seconds: Its active (timer) time, ``None`` when it has none.
        average_power: Its average power in watts, ``None`` when it recorded none.
        average_hr: Its average heart rate in bpm, ``None`` when it recorded none.
        calories: Its calories, ``None`` when it has none.
        calories_method: Where they came from, ``None`` without calories.
    """

    id: uuid.UUID
    activity_type: activity_constants.ActivityType
    local_date: date
    active_seconds: float | None
    average_power: int | None
    average_hr: int | None
    calories: int | None
    calories_method: activity_constants.CaloriesMethod | None


class RecordMeasure(StrEnum):
    """A value of an activity itself that a record ranks, named as the column that holds it."""

    DISTANCE = "distance"
    ELEVATION_GAIN = "elevation_gain"


@dataclass(frozen=True)
class RecordActivity:
    """An activity that takes a place for one of its own values.

    Attributes:
        activity_id: The activity.
        start_time: Its stored start.
        visible_start: The start as the viewer may learn it, or ``None``.
        timezone: The zone it was recorded in, or ``None`` when unknown or withheld from the viewer.
        value: The distance or elevation gain in meters.
    """

    activity_id: uuid.UUID
    start_time: datetime
    visible_start: datetime | None
    timezone: str | None
    value: int


@dataclass(frozen=True)
class RecordActivityPlace:
    """The place an activity took for one of its own values when it was done.

    Attributes:
        activity_id: The activity.
        value: The distance or elevation gain in meters.
        place: Its place among the activities that started before it.
    """

    activity_id: uuid.UUID
    value: int
    place: int


@dataclass(frozen=True)
class TrainingLoadInputs:
    """What the training load of a stand-alone activity or a leg reads of it.

    Attributes:
        id: The activity's ID.
        activity_type: Its type.
        local_date: The day it started on, in its own timezone.
        active_seconds: Its active (timer) time, ``None`` when it has none.
        distance: Its distance in meters.
        normalized_power: Its normalized power in watts, ``None`` when it recorded none.
        average_hr: Its average heart rate in bpm, ``None`` when it recorded none.
        workout_rpe: The athlete's perceived exertion, ``None`` when it has none.
    """

    id: uuid.UUID
    activity_type: activity_constants.ActivityType
    local_date: date
    active_seconds: float | None
    distance: int
    normalized_power: int | None
    average_hr: int | None
    workout_rpe: int | None


@dataclass(frozen=True)
class ActivityDayRef:
    """Which day a stand-alone activity or a leg took place on, and what kind it was.

    Attributes:
        id: The activity's ID.
        activity_type: Its type.
        local_date: The day it started on, in its own timezone.
        heart_rate_source: The heart-rate sensors its file names, ``None`` when unknown.
        is_leg: Whether it is a leg of a multisport activity.
    """

    id: uuid.UUID
    activity_type: activity_constants.ActivityType
    local_date: date
    heart_rate_source: activity_constants.HeartRateSource | None
    is_leg: bool


@dataclass(frozen=True)
class ActivityGarminGearRef:
    """Lightweight activity reference for assigning gear from Garmin Connect.

    Attributes:
        id: The activity id.
        garminconnect_gear_ids: The Garmin Connect gear UUIDs the activity was recorded with, in Garmin's order.
    """

    id: uuid.UUID
    garminconnect_gear_ids: tuple[str, ...]


@dataclass(frozen=True)
class ActivityThumbnailRef:
    """Lightweight activity reference for thumbnail maintenance.

    Carries only the fields the thumbnail subsystem needs (the activity id and
    the stored thumbnail key) so CRUD can hand out this DTO instead of leaking an
    ORM ``Activity`` row.
    """

    id: uuid.UUID
    map_thumbnail_path: str | None = None


@dataclass(frozen=True)
class ActivityTrackLeg:
    """A leg of a multisport activity on the global map, whose track is drawn in its own sport.

    Attributes:
        id: The leg's activity id.
        activity_type: The leg's activity type code.
    """

    id: uuid.UUID
    activity_type: int


@dataclass(frozen=True)
class ActivityTrackRef:
    """Lightweight activity reference for the global map.

    Carries what the map needs besides the track itself: the type for colouring, the name, distance and moving time
    for listing, the instants for ordering activities into journeys and the local dates for bucketing.

    Attributes:
        id: The activity id.
        activity_type: The activity type code.
        name: The activity name.
        distance: The distance in metres.
        total_timer_time: The moving time in seconds.
        start_time: When the activity started, in UTC.
        end_time: When the activity ended, in UTC.
        start_date: The local date the activity started on, in its own timezone.
        end_date: The local date the activity ended on, in its own timezone.
        legs: The legs of a multisport activity, which hold its tracks, in start order; empty for any other activity.
    """

    id: uuid.UUID
    activity_type: int
    name: str
    distance: int
    total_timer_time: float
    start_time: datetime
    end_time: datetime
    start_date: date
    end_date: date
    legs: tuple[ActivityTrackLeg, ...] = ()


@dataclass(frozen=True)
class ActivityLocationRef:
    """Lightweight activity reference for the reverse-geocoding backfill.

    Carries the activity id and its start point so CRUD can hand out this DTO instead of leaking
    an ORM ``Activity`` row when listing activities that still have no resolved
    city/town/country.

    Attributes:
        id: The activity.
        latitude: Latitude of where the activity starts, in degrees.
        longitude: Longitude of where the activity starts, in degrees.
    """

    id: uuid.UUID
    latitude: float
    longitude: float


@dataclass(frozen=True)
class ActivityFeedEntry:
    """A masked feed item paired with its unmasked persistence cursor.

    Attributes:
        activity: Client-facing activity with privacy masking applied.
        cursor_sort_value: Unmasked value the feed orders by: the start time, or the creation time
            where the owner hid the start.
        cursor_id: Raw activity id used to break sort-value ties.
    """

    activity: activity_schema.ActivityRead
    cursor_sort_value: datetime
    cursor_id: uuid.UUID


class ActivityCore(activity_schema.ActivityFields, activity_schema.ActivityHeavyFields):
    """Strict ingestion *input* schema.

    Extends the fields that describe an activity
    (:class:`~modules.activities.activity.schema.ActivityFields` and
    :class:`~modules.activities.activity.schema.ActivityHeavyFields`) — **not** the read
    :class:`~modules.activities.activity.schema.ActivityRead`. That distinction is
    the point: the read model adds the server-owned ``id`` and
    ``map_thumbnail_path``, which a producer must never supply, as would any future
    read-only field.

    Every ingestion producer builds this shape — the file parsers (incl. Garmin's
    ``.fit`` path), the Strava adapter, and the profile bulk-restore. It differs
    from the loose base in two enforced ways:

    * **Owner + start/end are required.** ``user_id`` is required and
      ``start_time``/``end_time`` may not be null — a missing owner or timestamp is
      rejected at construction (the boundary) instead of deep inside
      ``create_activity``.
    * **Times are normalized to UTC-aware at construction.** Parsers emit naive UTC
      wall-clock strings and providers emit ISO strings; the validator coerces both
      to aware UTC at the boundary. Producers pass their string output
      unchanged, while the stored value is always an aware
      ``datetime`` — and unlike the read schema, ``None`` is rejected rather than
      allowed through.

    It also carries the start point of the activity, which the server derives from the samples and never accepts
    from or returns to a client, so it is on this shape alone.

    Attributes:
        start_latitude: Latitude of where the activity starts, in degrees; ``None`` without a position.
        start_longitude: Longitude of where the activity starts, in degrees; ``None`` without a position.
    """

    user_id: uuid.UUID
    # Required (no default): ingestion must provide a start/end time; the validator
    # rejects a null/unparseable value and coerces the rest to aware UTC.
    start_time: datetime
    end_time: datetime
    start_latitude: float | None = Field(default=None, ge=-90, le=90)
    start_longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("start_time", "end_time", mode="before")
    @classmethod
    def _require_utc_aware(cls, value: object) -> datetime:
        """Coerce parser/provider datetime output to aware UTC; reject null values.

        Args:
            value: The datetime or ISO string to coerce.

        Returns:
            The aware UTC datetime.

        Raises:
            ValueError: When the value is neither a datetime nor an ISO string.
        """
        if not isinstance(value, datetime | str):
            raise ValueError("must be a valid, non-null datetime")
        return core_timezone.to_utc_aware(value)


@dataclass(frozen=True)
class SourceApp:
    """The app that sent an activity, and the app it relayed the recording for.

    Attributes:
        app_id: Reverse-domain name of the sending app, from its credential; ``None`` when it is not known.
        app_name: The name the app gave itself; without an ``app_id``, the name of the API key.
        origin_app: Package name or bundle id of the app that recorded the activity, as the sender claims it.
        origin_name: Its readable name.
    """

    app_id: str | None = None
    app_name: str | None = None
    origin_app: str | None = None
    origin_name: str | None = None


@dataclass(frozen=True)
class ImportSource:
    """Provenance of a parsed activity: what identifies it and how far its data is trusted.

    Attributes:
        channel: How the activity arrived, one of the ``SOURCE_CHANNEL_*`` constants, which the stored source records.
        content_hash: SHA-256 of the parsed file's contents, set by the file ingestion path for sources that carry no
            provider id (upload, bulk import). The ingestion service turns it into the activity's file source, so
            importing the same file again is a no-op. ``None`` for provider syncs, which are identified by their id.
        precedence: How much the source's data is trusted, one of the ``SOURCE_PRECEDENCE_*`` constants.
        retained_file_id: Opaque id of the retained source file row the activity is stored with. The core writes it
            on the activity it creates and on no leg; ``None`` when the source retains no file.
        linked_sources: Identities the importer knows the recording also has, which do not identify it, such as the
            Strava activity id of a file from a Strava export. The core stores each on the top-level activity the
            recording ends in; one the user already holds is left as it is. For a ``BETTER_SOURCE`` outcome the core
            stores none: the caller stages them after it recomputes the activity.
        app: The app that sent the file, stored with the file's source; empty for a provider sync and a bulk import.
    """

    channel: str
    content_hash: str | None = None
    precedence: int = activity_constants.SOURCE_PRECEDENCE_DEVICE_FILE
    retained_file_id: uuid.UUID | None = None
    linked_sources: tuple[NewSource, ...] = ()
    app: SourceApp = SourceApp()


@dataclass(frozen=True)
class NewSource:
    """One source row to stage with an activity: a single identity, a provider id or a file hash, or none at all.

    Attributes:
        kind: ``file``, ``garmin``, ``strava``, ``unknown`` or ``manual``.
        external_id: The provider's activity id as text; set for ``garmin`` and ``strava``.
        file_sha256: The file's SHA-256; set for ``file``.
        session_start: The start of the recording, whole seconds; ``None`` for a whole file (a multisport activity),
            for a Strava activity, for an unknown source and for a manual one.
        precedence: The source's precedence.
        channel: How the source reached the activity, one of the ``SOURCE_CHANNEL_*`` constants; ``None`` when it is
            not known.
        app: The app that sent it.
    """

    kind: str
    external_id: str | None
    file_sha256: str | None
    session_start: datetime | None
    precedence: int
    channel: str | None = None
    app: SourceApp = SourceApp()


#: The source of an activity whose recording is unknown: it has no identity, so it matches nothing.
UNKNOWN_SOURCE = NewSource(
    activity_constants.SOURCE_KIND_UNKNOWN, None, None, None, activity_constants.SOURCE_PRECEDENCE_UNKNOWN
)

#: The source of an activity the athlete entered by hand: it has no identity, and a recording of the effort outranks it.
MANUAL_SOURCE = NewSource(
    activity_constants.SOURCE_KIND_MANUAL,
    None,
    None,
    None,
    activity_constants.SOURCE_PRECEDENCE_MANUAL,
    activity_constants.SOURCE_CHANNEL_MANUAL,
)


@dataclass(frozen=True)
class SourceRead:
    """A stored source row, as the profile export and the tests read it.

    Attributes:
        activity_id: The activity the source belongs to.
        kind: ``file``, ``garmin``, ``strava`` or ``unknown``.
        external_id: The provider's activity id as text, for ``garmin`` and ``strava``.
        file_sha256: The file's SHA-256, for ``file``.
        session_start: The start of the recording in whole seconds, or ``None``.
        precedence: The source's precedence.
        channel: How the source reached the activity, or ``None`` when it is not known.
        app: The app that sent it.
        received_at: When the source reached the activity.
        is_primary: Whether the activity's data comes from it.
    """

    activity_id: uuid.UUID
    kind: str
    external_id: str | None
    file_sha256: str | None
    session_start: datetime | None
    precedence: int
    channel: str | None
    app: SourceApp
    received_at: datetime
    is_primary: bool


class IngestOutcome(StrEnum):
    """What storing a parsed activity did.

    Attributes:
        CREATED: A new activity was stored, with its source.
        REGROUPED: A multisport recording of efforts the owner has stored on their own: a new multisport activity was
            stored with the legs the owner did not have, and each stored activity became the leg it is a recording of.
        EXISTING: The owner already held the activity's source (or the recording has none and matches an effort), so
            nothing was stored.
        ATTACHED: The recording is of an effort the owner already has, so its source was added to that activity and the
            activity's data is as it was.
        BETTER_SOURCE: The recording is of an effort the owner already has and is a better record of it than any
            source the activity holds. Nothing was staged: the caller recomputes the activity from it, or attaches it.
    """

    CREATED = "created"
    REGROUPED = "regrouped"
    EXISTING = "existing"
    ATTACHED = "attached"
    BETTER_SOURCE = "better_source"


@dataclass(frozen=True)
class IngestResult:
    """The outcome of storing a parsed activity, with the activities the athlete sees.

    Attributes:
        activities: The stored activity, the existing one it was merged into, or for a file whose legs were stored on
            their own before groups existed, those legs.
        outcome: What was done.
        source: The source the recording identifies as, ``None`` when it has none.
        replaced_file_id: For ``BETTER_SOURCE``, the retained file row the activity references now.
        best_precedence: For ``BETTER_SOURCE``, the best precedence of the activity's sources when it was matched.
        better_legs: For ``REGROUPED``, the stored activities that became legs and of which the file's leg is a better
            record: nothing of the leg is staged on them, and the caller recomputes each from its leg, or attaches it.
    """

    activities: list[activity_schema.ActivityRead]
    outcome: IngestOutcome
    source: NewSource | None = None
    replaced_file_id: uuid.UUID | None = None
    best_precedence: int | None = None
    better_legs: tuple[BetterLeg, ...] = ()

    @property
    def activity(self) -> activity_schema.ActivityRead:
        """The first activity: the one a single recording stored or merged into."""
        return self.activities[0]


@dataclass(frozen=True)
class BetterLeg:
    """A stored activity a multisport file regrouped as one of its legs, with the leg that is a better record of it.

    Attributes:
        parsed: The file's leg.
        result: ``BETTER_SOURCE`` for the stored activity, with the leg's source.
    """

    parsed: ParsedActivity
    result: IngestResult


@dataclass(frozen=True)
class EffortCandidate:
    """A stored top-level activity that may be the same effort as a recording.

    Attributes:
        id: The activity.
        start_time: When it starts.
        end_time: When it ends.
        activity_type: Its stored sport type.
        is_hidden: Whether it is hidden.
    """

    id: uuid.UUID
    start_time: datetime
    end_time: datetime
    activity_type: int
    is_hidden: bool


#: A provider's activity id as text: a whole number of up to 19 digits, without leading zeros.
PROVIDER_ACTIVITY_ID_PATTERN = r"^(0|[1-9][0-9]{0,18})$"


class SourceArchiveRecord(BaseModel):
    """A source as the profile archive carries it, with one identity, a provider id or a file hash, or none if unknown.

    Attributes:
        activity_id: The id the activity had when the archive was written.
        kind: ``file``, ``garmin``, ``strava`` or ``unknown``.
        external_id: The provider's activity id as the text of a whole number up to 19 digits, for ``garmin`` and
            ``strava``; a number is read as its text.
        file_sha256: The file's SHA-256, for ``file``.
        session_start: The start of the recording in whole seconds, or ``None``.
        precedence: The source's precedence.
        channel: How the source reached the activity, or ``None`` when the archive does not say.
        app_id: Reverse-domain name of the app that sent it, or ``None`` when the archive does not say.
        app_name: The name the app gave itself, or the name of the API key.
        origin_app: Package name or bundle id of the app that recorded it.
        origin_name: Its readable name.
        is_primary: Whether the activity's data comes from it; false when the archive does not say.
    """

    activity_id: uuid.UUID
    kind: activity_constants.SourceKind
    external_id: str | None = Field(default=None, pattern=PROVIDER_ACTIVITY_ID_PATTERN)
    file_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    session_start: datetime | None = None
    precedence: int = Field(
        ge=activity_constants.SOURCE_PRECEDENCE_MANUAL, le=activity_constants.SOURCE_PRECEDENCE_DEVICE_FILE
    )
    channel: activity_constants.SourceChannel | None = None
    app_id: client_apps_contracts.AppId | None = None
    app_name: str | None = Field(default=None, max_length=100)
    origin_app: core_types.OriginApp | None = None
    origin_name: core_types.AppName | None = None
    is_primary: bool = False

    @property
    def app(self) -> SourceApp:
        """The app that sent the source."""
        return SourceApp(self.app_id, self.app_name, self.origin_app, self.origin_name)

    @field_validator("external_id", mode="before")
    @classmethod
    def _id_as_text(cls, value: object) -> object:
        """Read a whole-number provider id given as a number as its text, as the activity reads it back.

        Args:
            value: The raw field value.

        Returns:
            The text of an integer that is not a boolean, the value as it is otherwise.
        """
        return str(value) if isinstance(value, int) and not isinstance(value, bool) else value

    @model_validator(mode="after")
    def _one_identity(self) -> SourceArchiveRecord:
        """Require one identity for a known source and none for an unknown or a manual one, and the manual precedence.

        Returns:
            The record.

        Raises:
            ValueError: When a known source has both or neither, or an identity-less one has either, or when the
                precedence is the manual one for a recording or another one for a manual source.
        """
        if (self.kind == activity_constants.SOURCE_KIND_MANUAL) != (
            self.precedence == activity_constants.SOURCE_PRECEDENCE_MANUAL
        ):
            raise ValueError("only a manual source has the manual precedence")
        identities = (self.external_id is not None) + (self.file_sha256 is not None)
        if self.kind in activity_constants.IDENTITYLESS_SOURCE_KINDS:
            if identities:
                raise ValueError(f"a {self.kind} source has neither external_id nor file_sha256")
        elif identities != 1:
            raise ValueError("a source has exactly one of external_id and file_sha256")
        return self


class ImportedActivity(NamedTuple):
    """A stored activity as the review of the bulk import that touched it reads it.

    Attributes:
        id: The activity.
        name: Its name.
        activity_type: Its sport.
        start_time: When it started.
        is_leg: Whether it is a leg of a multisport activity.
        has_other_source: Whether it, or one of its legs, holds a source that did not arrive by a bulk import.
        changed: Whether it, or one of its legs, was changed since it was stored: an edit, a change of its gear.
    """

    id: uuid.UUID
    name: str | None
    activity_type: activity_constants.ActivityType
    start_time: datetime
    is_leg: bool
    has_other_source: bool
    changed: bool


class DeletedActivity(NamedTuple):
    """An activity a delete removed, as its ``activity.deleted`` event names it.

    Attributes:
        id: The id the activity had.
        file_id: The retained source file row it referenced, ``None`` for an activity with no file row.
    """

    id: uuid.UUID
    file_id: uuid.UUID | None


@dataclass
class ParsedActivity:
    """Canonical, format-agnostic parsed activity that the core stores.

    Every ingestion source (the file parsers, Strava, Garmin, profile imports)
    produces this shape; :func:`ingestion_service.store_parsed_activity` persists
    it without any knowledge of where it came from. This is the seam that makes
    parsing irrelevant to the activities core.

    Attributes:
        activity: The strict ``ActivityCore`` input schema to persist.
        components: Parsed child-package data keyed by contributor key.
        source: Where the activity came from.
    """

    activity: ActivityCore
    components: dict[str, object] = field(default_factory=dict)
    source: ImportSource | None = None


@dataclass
class ParsedFile:
    """Everything one activity file yielded — the file parsers' return contract.

    A single file does not always mean a single activity: a multi-session ``.fit``
    holds several, and the ingestion core must not have to know which formats do
    that. Every parser therefore returns this shape, and the core simply iterates
    ``activities``. Before this existed, the core branched on the extension and
    called the FIT-specific split/build helpers itself, which put format knowledge
    back in the one place that is supposed to be format-agnostic.

    Attributes:
        activities: The parsed activities, in file order. Empty when the file held
            nothing importable. A multisport file's legs are here.
        parent: The multisport activity the ``activities`` are the legs of; ``None``
            for every other file.
    """

    activities: list[ParsedActivity] = field(default_factory=list)
    parent: ParsedActivity | None = None
