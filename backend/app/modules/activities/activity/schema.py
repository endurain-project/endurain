"""Pydantic schemas for activity API request/response payloads.

Internal shapes — the ingestion contract (``ParsedActivity`` and friends) and the
CRUD read projections (the ``*Ref`` DTOs) — live in ``contracts.py`` so this module
stays exactly what the API serializes.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictStr,
    StringConstraints,
    field_validator,
)

import core.job_status as core_job_status
import core.pagination as core_pagination
import core.partial_update as core_partial_update
import core.sanitization as core_sanitization
import core.timezone as core_timezone
import core.types as core_types
import modules.activities.activity.constants as activity_constants
import modules.users.users.schema as users_schema
import modules.users.users_goals.schema as user_goals_schema

#: The activity type of a stored row or an ingestion producer, which hand over the stored integer. A request
#: field is the plain enum instead, which refuses the integer.
StoredActivityType = Annotated[
    activity_constants.ActivityType, BeforeValidator(activity_constants.ActivityType.accept_stored)
]
#: The media type of a stored row, which hands over the stored integer.
StoredMediaType = Annotated[activity_constants.MediaType, BeforeValidator(activity_constants.MediaType.accept_stored)]
#: The visibility of a stored row or an ingestion producer, which hand over the stored integer.
StoredActivityVisibility = Annotated[
    activity_constants.ActivityVisibility, BeforeValidator(activity_constants.ActivityVisibility.accept_stored)
]
#: Where the calories of a stored row or a restored activity came from, which hand over the stored integer.
StoredCaloriesMethod = Annotated[
    activity_constants.CaloriesMethod, BeforeValidator(activity_constants.CaloriesMethod.accept_stored)
]
#: The heart-rate sensors of a stored row or a restored activity, which hand over the stored integer.
StoredHeartRateSource = Annotated[
    activity_constants.HeartRateSource, BeforeValidator(activity_constants.HeartRateSource.accept_stored)
]
#: The pool's unit and the stroke of a stored row or a restored activity, which hand over the stored integer.
StoredPoolLengthUnit = Annotated[
    activity_constants.PoolLengthUnit, BeforeValidator(activity_constants.PoolLengthUnit.accept_stored)
]
StoredSwimStroke = Annotated[
    activity_constants.SwimStroke, BeforeValidator(activity_constants.SwimStroke.accept_stored)
]


def _fits_once_sanitized(text: str) -> str:
    """Refuse text whose sanitized form is longer than storage keeps.

    Sanitizing can lengthen text (each link gains a ``rel``), so text within the length limit can outgrow it; storing
    it would cut the end off without telling the client.

    Args:
        text: The client-sent text.

    Returns:
        The text, unchanged.

    Raises:
        ValueError: The sanitized text is longer than :data:`core.sanitization.MAX_MARKDOWN_LENGTH`.
    """
    if len(core_sanitization.clean_markdown(text)) > core_sanitization.MAX_MARKDOWN_LENGTH:
        raise ValueError(
            f"Text must be at most {core_sanitization.MAX_MARKDOWN_LENGTH} characters once its HTML is sanitized"
        )
    return text


#: A client-sent description or note: at most 2500 characters, also once sanitized for storage.
LongText = Annotated[StrictStr, Field(max_length=2500), AfterValidator(_fits_once_sanitized)]
ActivityName = core_types.DisplayName


class ActivityFields(BaseModel):
    """The fields every shape of an activity has, less the heavy one and the three that differ by shape.

    :class:`ActivitySummaryBase` adds ``user_id``, ``start_time`` and ``end_time`` as optional, for the read
    shapes; the ingestion contract (:class:`~modules.activities.activity.contracts.ActivityCore`) adds them as
    required. A shape that declares a field as required never extends one that declares it as optional.

    Split out from :class:`Activity` so the ingestion contract
    (:class:`~modules.activities.activity.contracts.ActivityCore`) can extend
    *this* rather than the read model. Inheriting from the read model would make
    every field added for the API a valid ingestion input — including server-owned
    ones like ``id`` and ``map_thumbnail_path``, which a producer must never be
    able to set. The two shapes share their common ground explicitly and each
    adds only what it owns.

    Attributes:
        description: Public activity description.
        distance: Total distance in meters.
        name: Activity name.
        activity_type: The sport type.
        timezone: IANA timezone the activity was recorded in. Clients render
            ``start_time``/``end_time`` in this zone to show the athlete's
            local wall clock.
        total_elapsed_time: Total elapsed wall-clock time in
            seconds.
        total_timer_time: Active timer time in seconds.
        city: City where the activity took place.
        town: Town where the activity took place.
        country: Country where the activity took place.
        created_at: Record creation as a timezone-aware UTC instant.
        elevation_gain: Total elevation gain in meters.
        elevation_loss: Total elevation loss in meters.
        pace: Average pace in seconds per meter.
        average_speed: Average speed in meters per second.
        max_speed: Maximum speed in meters per second.
        average_power: Average power output in watts.
        max_power: Maximum power output in watts.
        normalized_power: Normalized power in watts.
        average_hr: Average heart rate in bpm.
        max_hr: Maximum heart rate in bpm.
        average_cad: Average cadence in rpm/spm.
        max_cad: Maximum cadence in rpm/spm.
        workout_feeling: Subjective feeling rating (0-100).
        workout_rpe: Rate of perceived exertion (10-100).
        calories: Calories burned in kilocalories.
        calories_method: Where ``calories`` came from; ``None`` without calories. A parser leaves it unset, so
            calories it hands over are recorded; a restore hands over the method the archive holds.
        visibility: Visibility level of the activity
            (0 - public, 1 - followers, 2 - private).
        gear_ids: The gear the activity was done with, at most one of each gear type, in id order.
        strava_gear_id: Strava gear identifier.
        strava_activity_id: Strava activity identifier.
        garminconnect_activity_id: Garmin Connect activity
            identifier.
        garminconnect_gear_ids: The Garmin Connect gear identifiers the activity was recorded with, in Garmin's order.
        is_hidden: Whether the activity is hidden.
        hide_start_time: Hide the start time from others.
        hide_location: Hide location data from others.
        hide_map: Hide the map from others.
        hide_hr: Hide heart rate data from others.
        hide_calories: Hide calories from others.
        hide_power: Hide power data from others.
        hide_cadence: Hide cadence data from others.
        hide_elevation: Hide elevation data from others.
        hide_speed: Hide speed data from others.
        hide_pace: Hide pace data from others.
        hide_laps: Hide lap data from others.
        hide_workout_sets_steps: Hide workout sets and steps.
        hide_gear: Hide gear information from others.
        hide_photos: Hide photos from others.
        trim_start_ms: First sample offset the activity keeps, in milliseconds from its start; null together with
            ``trim_end_ms`` when the activity is not trimmed. A parser never sets it, a profile restore carries it.
        trim_end_ms: Last sample offset the activity keeps, in milliseconds from its start; null together with
            ``trim_start_ms`` when the activity is not trimmed.
        tracker_manufacturer: Device manufacturer name.
        tracker_model: Device model name.
        heart_rate_source: The heart-rate sensors the file says were in use; ``None`` without an average heart rate or
            when the file does not say.
        total_cycles: Total number of cycles (e.g., pedal strokes) recorded.
        pool_length: Length of the pool of a lap swim, in metres.
        pool_length_unit: The unit the pool is measured in.
        length_count: Pool lengths swum, rests left out; ``None`` unless the file times each of them, so the active
            time divided by it is the time of a length.
        swim_stroke: The stroke of a lap swim, ``mixed`` for several.
    """

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    description: str | None = Field(default=None, max_length=2500)
    distance: int = Field(ge=0, description="Total distance in meters")
    name: str = Field(max_length=250)
    activity_type: StoredActivityType
    timezone: str | None = Field(default=None, max_length=250)
    total_elapsed_time: float | None = Field(default=None, ge=0, description="Total elapsed wall-clock time in seconds")
    total_timer_time: float | None = Field(default=None, ge=0, description="Active timer time in seconds")
    city: str | None = Field(default=None, max_length=250)
    town: str | None = Field(default=None, max_length=250)
    country: str | None = Field(default=None, max_length=250)
    created_at: datetime | None = None
    elevation_gain: int | None = Field(default=None, description="Total elevation gain in meters")
    elevation_loss: int | None = Field(default=None, description="Total elevation loss in meters")
    pace: float | None = Field(default=None, description="Average pace in seconds per meter")
    average_speed: float | None = Field(default=None, description="Average speed in meters per second")
    max_speed: float | None = Field(default=None, description="Maximum speed in meters per second")
    average_power: int | None = Field(default=None, description="Average power output in watts")
    max_power: int | None = Field(default=None, description="Maximum power output in watts")
    normalized_power: int | None = Field(default=None, description="Normalized power in watts")
    average_hr: int | None = Field(default=None, ge=0, description="Average heart rate in beats per minute")
    max_hr: int | None = Field(default=None, ge=0, description="Maximum heart rate in beats per minute")
    average_cad: int | None = Field(
        default=None,
        ge=0,
        description="Average cadence in revolutions per minute (steps per minute on foot)",
    )
    max_cad: int | None = Field(
        default=None,
        ge=0,
        description="Maximum cadence in revolutions per minute (steps per minute on foot)",
    )
    workout_feeling: int | None = Field(
        default=None, ge=0, le=100, description="Subjective feeling score from 0 to 100"
    )
    workout_rpe: int | None = Field(
        default=None, ge=10, le=100, description="Rate of perceived exertion score from 10 to 100"
    )
    calories: int | None = Field(default=None, ge=0, description="Energy burned in kilocalories")
    calories_method: StoredCaloriesMethod | None = Field(
        default=None,
        description=(
            "Where calories came from: recorded by the file or provider, or estimated from power, heart rate or the "
            "activity type's metabolic equivalent (met); null without calories"
        ),
    )
    visibility: StoredActivityVisibility | None = None
    gear_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=activity_constants.MAX_GEARS_PER_ACTIVITY,
        description="The gear the activity was done with, at most one of each gear type, in id order",
    )
    strava_gear_id: str | None = Field(default=None, max_length=45)
    strava_activity_id: int | None = None
    garminconnect_activity_id: int | None = None
    garminconnect_gear_ids: list[Annotated[str, StringConstraints(max_length=45)]] = Field(
        default_factory=list,
        description="The Garmin Connect gear identifiers the activity was recorded with, in Garmin's order",
    )
    is_hidden: bool = False
    hide_start_time: bool | None = None
    hide_location: bool | None = None
    hide_map: bool | None = None
    hide_hr: bool | None = None
    hide_calories: bool | None = None
    hide_power: bool | None = None
    hide_cadence: bool | None = None
    hide_elevation: bool | None = None
    hide_speed: bool | None = None
    hide_pace: bool | None = None
    hide_laps: bool | None = None
    hide_workout_sets_steps: bool | None = None
    hide_gear: bool | None = None
    hide_photos: bool | None = None
    trim_start_ms: int | None = Field(
        default=None, description="First sample offset to keep, in milliseconds from the start"
    )
    trim_end_ms: int | None = Field(
        default=None, description="Last sample offset to keep, in milliseconds from the start"
    )
    tracker_manufacturer: str | None = Field(default=None, max_length=250)
    tracker_model: str | None = Field(default=None, max_length=250)
    heart_rate_source: StoredHeartRateSource | None = Field(
        default=None,
        description=(
            "The heart-rate sensors the activity's file says were in use: external (a paired sensor), wrist (the "
            "device's own optical sensor alone) or mixed (each for part of the file); null without heart rate or when "
            "the file does not say"
        ),
    )
    total_cycles: int | None = Field(
        default=None, ge=0, description="Number of cycles recorded, such as pedal strokes or strides"
    )
    pool_length: float | None = Field(
        default=None, gt=0, description="Length of the pool of a lap swim, in meters; null when not recorded"
    )
    pool_length_unit: StoredPoolLengthUnit | None = Field(
        default=None,
        description="The unit the pool is measured in, which `pool_length` is converted from: metres or yards",
    )
    length_count: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Number of pool lengths swum, rests left out. The average SWOLF is `total_timer_time` plus `total_cycles`, "
            "divided by it. Null when the file does not time every length"
        ),
    )
    swim_stroke: StoredSwimStroke | None = Field(
        default=None, description="The stroke of a lap swim, mixed for several; null when not recorded"
    )

    @field_validator("timezone", mode="after")
    @classmethod
    def _canonicalize_timezone(cls, value: str | None) -> str | None:
        """Store a legacy timezone alias under its canonical IANA name.

        Args:
            value: The timezone name, or None.

        Returns:
            The canonical name.
        """
        return core_timezone.canonical(value)

    @field_validator("created_at", mode="before")
    @classmethod
    def _normalize_to_utc_aware(cls, value: object) -> object:
        """Accept the ingestion producers' ISO strings, expose an aware UTC datetime.

        The field type is ``datetime | None`` so the API promises a ``date-time``
        and generated clients type a timestamp as one, not as ``string | Date``.
        This pre-validator keeps every producer working by normalizing whatever
        it passes (naive UTC wall clock from the file parsers, offset-carrying
        ISO strings from the providers) to an aware UTC instant.

        Args:
            value: An ISO string or datetime.

        Returns:
            The aware UTC datetime, or the input unchanged when it is not a date.
        """
        return core_timezone.to_utc_aware(value) if isinstance(value, str) else value


class ActivitySummaryBase(ActivityFields):
    """The fields that describe an activity, less the heavy one the lists leave out.

    The list responses (:class:`ActivitySummaryRead`) carry exactly these. :class:`ActivityBase`
    adds the owner's fields of the full read and the write shapes.

    Attributes:
        user_id: ID of the owning user.
        start_time: Activity start as a timezone-aware UTC instant.
        end_time: Activity end as a timezone-aware UTC instant.
    """

    user_id: uuid.UUID | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None

    @field_validator("start_time", "end_time", mode="before")
    @classmethod
    def _normalize_times_to_utc_aware(cls, value: object) -> object:
        """Accept the producers' ISO strings, expose an aware UTC datetime.

        Args:
            value: An ISO string or datetime.

        Returns:
            The aware UTC datetime, or the input unchanged when it is not a date.
        """
        return core_timezone.to_utc_aware(value) if isinstance(value, str) else value


class ActivityHeavyFields(BaseModel):
    """The owner's fields no list screen shows.

    Attributes:
        private_notes: Private notes visible only to owner.
        excluded_from_thresholds: Whether no training threshold is detected from the activity; ``None`` for anyone but
            the owner.
    """

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    private_notes: str | None = Field(default=None, max_length=2500)
    excluded_from_thresholds: bool | None = Field(
        default=None,
        description="Whether the owner leaves the activity out of the detected training thresholds; null for anyone "
        "but the owner",
    )


class ActivityBase(ActivitySummaryBase, ActivityHeavyFields):
    """Every field that describes an activity, shared by the read and write shapes.

    :class:`ActivitySummaryBase` plus :class:`ActivityHeavyFields`; see the first for the
    attribute documentation and for why the ingestion contract extends this rather than the read model.
    """


class ActivityMediaEmbedded(BaseModel):
    """A photo of an activity, as embedded in an activity list response.

    The activity media package extends this with the same fields for its own endpoints, so
    the root package declares the shape it embeds without importing that package.

    Attributes:
        id: Media record identifier.
        activity_id: The activity the photo belongs to.
        media_type: Media kind.
        url: Signed, servable address of the photo.
        latitude: Latitude the photo was taken at, in degrees; ``None`` when its file did not say, the activity hides
            it from the viewer or the activity's detail is locked.
        longitude: Longitude the photo was taken at, set and withheld with ``latitude``.
        taken_at: When the photo was taken; ``None`` when its file did not say or the activity hides it.
    """

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    activity_id: uuid.UUID
    media_type: StoredMediaType
    url: str = Field(min_length=1)
    latitude: float | None = Field(
        description="Latitude the photo was taken at, in degrees; null when its file did not say, while the activity "
        "is older than the days its owner's account sees in detail, and for anyone but the owner while the activity "
        "hides its map or location"
    )
    longitude: float | None = Field(
        description="Longitude the photo was taken at, in degrees; null whenever `latitude` is"
    )
    taken_at: datetime | None = Field(
        description="When the photo was taken; null when its file did not say, and for anyone but the owner while the "
        "activity hides its start time"
    )


class ActivitySocialSummary(BaseModel):
    """The likes and comments of an activity, as embedded in a signed-in viewer's activity read.

    The activity social package reads the rows; the root package declares the shape it embeds without importing it.

    Attributes:
        like_count: Number of likes the activity received.
        comment_count: Number of comments on the activity.
        viewer_like_id: ID of the viewer's own like, if any.
        is_like_list_visible: Whether the viewer may list who liked: the owner and accepted followers.
        recent_likers: Up to three of the latest likers, newest like first; empty unless the viewer may list who
            liked, and without a liker whose account is inactive or awaiting approval.
    """

    like_count: int = Field(ge=0, description="Number of likes the activity received")
    comment_count: int = Field(ge=0, description="Number of comments on the activity")
    viewer_like_id: uuid.UUID | None = Field(default=None, description="ID of the viewer's own like, if any")
    is_like_list_visible: bool = Field(
        default=False, description="Whether the viewer may list who liked: the owner and accepted followers"
    )
    recent_likers: list[users_schema.UserPublicRead] = Field(
        default_factory=list,
        max_length=activity_constants.MAX_RECENT_LIKERS,
        description="Up to three of the latest likers, newest like first; empty unless the viewer may list who liked",
    )


class RecordEffortFields(BaseModel):
    """What an effort for a record measured. Only the fields that the record measures are set.

    Attributes:
        record_type: The record.
        activity_id: The activity the effort is from.
        elapsed_seconds: The time over the distance of a fastest-distance record.
        distance_meters: The distance of a fastest-distance record, or that of the longest-distance one.
        average_power_watts: The mean power of a power record.
        duration_seconds: The window of a power record.
        elevation_gain_meters: The elevation gain of the most-elevation record.
    """

    record_type: activity_constants.RecordType = Field(..., description="The record")
    activity_id: uuid.UUID = Field(..., description="The activity the effort is from")
    elapsed_seconds: float | None = Field(
        default=None,
        description="Elapsed time over the distance in seconds, pauses included, for a fastest distance",
    )
    distance_meters: float | None = Field(
        default=None, description="Distance in meters, for a fastest distance and a longest distance"
    )
    average_power_watts: float | None = Field(default=None, description="Mean power in watts, for a best power")
    duration_seconds: int | None = Field(default=None, description="Length of the window in seconds, for a best power")
    elevation_gain_meters: int | None = Field(default=None, description="Elevation gain in meters, for the most")


class ThumbnailPosition(BaseModel):
    """A point of an activity's map thumbnail.

    Attributes:
        x: The share of the width from the left edge.
        y: The share of the height from the top edge.
    """

    x: float = Field(..., description="Share of the width from the left edge, 0 to 1")
    y: float = Field(..., description="Share of the height from the top edge, 0 to 1")


class ActivityRecordEmbedded(RecordEffortFields):
    """A place an activity took in a record, as embedded in a signed-in viewer's activity read.

    The best efforts package ranks the efforts; the root package declares the shape it embeds without importing it.

    Attributes:
        start_offset_seconds: Where in the activity that holds the record the effort starts; ``None`` for a record of
            the whole activity.
        end_offset_seconds: Where in that activity it ends.
        thumbnail_position: Where the effort ends on the map thumbnail of the activity read, for the
            first record listed, which is the one to show there; ``None`` for the others, without a thumbnail the
            viewer is served, or for a record of the whole activity.
        rank_when_set: The place the effort took when it was set.
    """

    start_offset_seconds: float | None = Field(
        default=None,
        description="Where the effort starts, in seconds from the start of `activity_id`; `null` for a record of the "
        "whole activity",
    )
    end_offset_seconds: float | None = Field(
        default=None, description="Where the effort ends, in seconds from the start of `activity_id`"
    )
    thumbnail_position: ThumbnailPosition | None = Field(
        default=None,
        description="Where the effort ends on the image at `map_thumbnail_url`. Only the first record "
        "listed has it, when there is an image and the record is not of the whole activity",
    )
    rank_when_set: int = Field(
        ...,
        ge=1,
        le=3,
        description="The place, 1 to 3, the effort took among the ones you may see from activities that started before",
    )


class ActivityCompletedGoalEmbedded(BaseModel):
    """A goal of its owner an activity completed, as embedded in a signed-in viewer's activity read.

    It names the goal without its target or the total, which stay with the owner.

    Attributes:
        interval: The period of the goal.
        activity_type: The group of activity types the goal counts.
        goal_type: What the goal adds up.
    """

    interval: user_goals_schema.Interval = Field(..., description="Period of the goal")
    activity_type: user_goals_schema.GoalActivityType = Field(
        ..., description="Group of activity types the goal counts"
    )
    goal_type: user_goals_schema.GoalType = Field(..., description="What the goal adds up")


class _ActivityServerFields(BaseModel):
    """The fields the **server** owns: read out of a stored row, never accepted from an ingestion producer.

    That is why they live here rather than on the shared base.

    Attributes:
        id: Unique activity identifier, assigned on insert.
        parent_activity_id: The multisport activity this one is a leg of; null on every other activity, including
            the multisport activity itself.
        map_thumbnail_path: Storage key of the generated map thumbnail, written
            by the thumbnail subsystem reacting to ``activity.created``. Server-side
            only: it is excluded from serialization, so a client never receives it.
        map_thumbnail_url: The servable, token-gated URL of the thumbnail, set by
            the service layer for a viewer allowed to see the map.
        updated_at: When the activity last changed, including a change the server derives (thumbnail, media).
        media: The activity's photos with signed URLs, set by the service layer on the feed, the list of a user's
            activities and the detail, for a viewer they are not hidden from, and empty elsewhere.
        social: The activity's likes and comment counts and the viewer's own like, set by the service layer on the
            feed, the list of a user's activities, the signed-in activity read and detail and an edit; null elsewhere.
        records: The places the activity and its legs took in the owner's records, best first, set by the service layer
            where ``social`` is and empty elsewhere.
        completed_goals: The owner's goals the activity and its legs completed, longest period first, set by the
            service layer where ``social`` is and empty elsewhere.
    """

    id: uuid.UUID
    parent_activity_id: uuid.UUID | None = None
    map_thumbnail_path: str | None = Field(default=None, max_length=500, exclude=True)
    map_thumbnail_url: str | None = None
    version: int | None = Field(default=None, ge=1)
    updated_at: datetime | None = None
    media: list[ActivityMediaEmbedded] = Field(
        default_factory=list,
        description="The activity's photos; set on the feed, a user's activities, the legs and the detail, and empty "
        "elsewhere and while the activity hides them from the viewer",
    )
    social: ActivitySocialSummary | None = Field(
        default=None,
        description="Likes and comment counts and the viewer's own like; set on the feed, a user's activity "
        "list, the activity read and detail and an edit for a signed-in viewer, null elsewhere",
    )
    records: list[ActivityRecordEmbedded] = Field(
        default_factory=list,
        max_length=len(activity_constants.RecordType),
        description="The places, 1 to 3, the activity took in its owner's records when it was done, best first and "
        "one per record, the best of its legs included; set where `social` is and empty elsewhere, and when its "
        "detail is locked",
    )
    completed_goals: list[ActivityCompletedGoalEmbedded] = Field(
        default_factory=list,
        max_length=len(user_goals_schema.Interval)
        * len(user_goals_schema.GoalActivityType)
        * len(user_goals_schema.GoalType),
        description="The goals of its owner the activity completed, longest period first, the ones its legs completed "
        "included; set where `social` is and empty elsewhere, and for another user unless the owner shares them",
    )


class ActivitySummaryRead(ActivitySummaryBase, _ActivityServerFields):
    """A stored activity as the list responses return it.

    It is without ``private_notes``, ``excluded_from_thresholds`` and ``sources``, which are on
    ``GET /activities/{activity_id}`` (:class:`ActivityRead`).
    """


class ActivitySourceRead(BaseModel):
    """Where an activity's data came from, and how it arrived.

    Attributes:
        kind: What the source is: an imported ``file``, a ``garmin`` or ``strava`` activity, or ``unknown`` when
            nothing says where the recording came from.
        external_id: The provider's activity id, for a ``garmin`` or ``strava`` source.
        channel: How the source reached the activity: ``upload``, ``bulk_import``, ``strava_sync`` or
            ``garmin_sync``; null when it is not known.
        is_primary: Whether the activity's data comes from this source; true for one of the activity's sources.
        app_id: Reverse-domain name of the app that sent it, as the app claims it.
        app_name: The name the app gave itself; without an ``app_id``, the name of the API key.
        origin_app: Package name or bundle id of the app that recorded it, as the sender claims it.
        origin_name: Its readable name.
        received_at: When the source reached the activity.
    """

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    kind: activity_constants.SourceKind = Field(
        description="What the source is: an imported file, a Garmin or Strava activity, or unknown"
    )
    external_id: str | None = Field(
        default=None, description="The provider's activity id, for a Garmin or Strava source"
    )
    channel: activity_constants.SourceChannel | None = Field(
        default=None, description="How the source reached the activity; null when it is not known"
    )
    is_primary: bool = Field(
        default=False, description="Whether the activity's data comes from this source; true for exactly one"
    )
    app_id: str | None = Field(
        default=None,
        description="Reverse-domain name of the app that sent the activity, as the app claims it; null when it is not "
        "known, and for an API key",
    )
    app_name: str | None = Field(
        default=None,
        description="Name the app gave itself, unverified; without an `app_id`, the name of the API key that sent it",
    )
    origin_app: str | None = Field(
        default=None,
        description="Package name or bundle id of the app that recorded the activity, when the sender relayed it",
    )
    origin_name: str | None = Field(
        default=None, description="Readable name of the app that recorded the activity, as the sender gave it"
    )
    received_at: datetime = Field(description="When the source reached the activity, a timezone-aware UTC instant")


class ActivityRead(ActivityBase, _ActivityServerFields):
    """Schema representing a stored fitness activity — what the API returns.

    :class:`ActivityBase` plus the server-owned fields.

    Attributes:
        sources: Where the activity's data came from, oldest first; the owner's only, empty for anyone else.
    """

    sources: list[ActivitySourceRead] = Field(
        default_factory=list,
        description="Where the activity's data came from, oldest first; the owner's only, empty for anyone else",
    )


class ActivitySportStats(BaseModel):
    """Aggregated stats for a single sport over a timeframe.

    Attributes:
        distance: Total distance in meters.
        time: Total active time in seconds.
        calories: Total calories burned.
    """

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    distance: float = Field(default=0.0, ge=0, description="Total distance in meters")
    time: float = Field(default=0.0, ge=0, description="Total active time in seconds")
    calories: float = Field(default=0.0, ge=0, description="Total energy burned in kilocalories")


class ActivityStatsRead(BaseModel):
    """Per-sport aggregated stats for a timeframe (week/month).

    Attributes:
        run: Stats for running activities.
        bike: Stats for cycling activities.
        swim: Stats for swimming activities.
        walk: Stats for walking activities.
        hike: Stats for hiking activities.
        rowing: Stats for rowing activities.
        snow_ski: Stats for snow skiing activities.
        snowboard: Stats for snowboarding activities.
        windsurf: Stats for windsurfing activities.
        stand_up_paddling: Stats for SUP activities.
        surf: Stats for surfing activities.
        kayaking: Stats for kayaking activities.
        sailing: Stats for sailing activities.
        snow_shoeing: Stats for snowshoeing activities.
        inline_skating: Stats for inline skating activities.
        climbing: Stats for rock climbing, indoor climbing and bouldering activities.
        kitesurf: Stats for kitesurfing activities.
        other: Stats for activity types that belong to none of the sports above.
    """

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    run: ActivitySportStats = Field(default_factory=ActivitySportStats)
    bike: ActivitySportStats = Field(default_factory=ActivitySportStats)
    swim: ActivitySportStats = Field(default_factory=ActivitySportStats)
    walk: ActivitySportStats = Field(default_factory=ActivitySportStats)
    hike: ActivitySportStats = Field(default_factory=ActivitySportStats)
    rowing: ActivitySportStats = Field(default_factory=ActivitySportStats)
    snow_ski: ActivitySportStats = Field(default_factory=ActivitySportStats)
    snowboard: ActivitySportStats = Field(default_factory=ActivitySportStats)
    windsurf: ActivitySportStats = Field(default_factory=ActivitySportStats)
    stand_up_paddling: ActivitySportStats = Field(default_factory=ActivitySportStats)
    surf: ActivitySportStats = Field(default_factory=ActivitySportStats)
    kayaking: ActivitySportStats = Field(default_factory=ActivitySportStats)
    sailing: ActivitySportStats = Field(default_factory=ActivitySportStats)
    snow_shoeing: ActivitySportStats = Field(default_factory=ActivitySportStats)
    inline_skating: ActivitySportStats = Field(default_factory=ActivitySportStats)
    climbing: ActivitySportStats = Field(default_factory=ActivitySportStats)
    kitesurf: ActivitySportStats = Field(default_factory=ActivitySportStats)
    other: ActivitySportStats = Field(default_factory=ActivitySportStats)


#: One page of activities. Aliases the shared :class:`core.pagination.Page` so
#: the activities list endpoints and every other module's return the same
#: envelope rather than each inventing its own.
ActivityPage = core_pagination.Page[ActivitySummaryRead]


class ActivityFeedPage(core_pagination.CursorPage[ActivitySummaryRead]):
    """One keyset slice of the following feed.

    The feed takes inserts at the head continuously, so offset paging would repeat and skip rows
    across requests.

    Attributes:
        users: The public profile of each owner on this slice, keyed by user ID, one entry per
            owner however many of their activities the slice holds. It is the projection
            ``GET /users/{user_id}`` returns, so the client needs no lookup per owner. An owner
            who is inactive or awaiting approval has no entry.
    """

    users: dict[uuid.UUID, users_schema.UserPublicRead] = Field(
        default_factory=dict,
        description="Public profile of each activity owner on this slice, keyed by user ID",
    )


class ActivitiesBulkEditStatus(core_job_status.JobStatusOpenFailure):
    """Where a queued bulk edit across a user's activities is."""

    kind: Literal["activities_bulk_edit"]


class ActivitiesBulkEdit(core_partial_update.NotClearable):
    """Schema for a bulk (PATCH) update across the caller's own activities.

    Every field is optional and only the fields present in the request body are
    applied, so adding a second bulk-editable attribute later does not need a
    new endpoint. Unknown fields are rejected (``extra="forbid"``) rather than
    silently ignored, which is what stops a typo'd field from looking like a
    successful no-op.

    Attributes:
        visibility: Visibility to apply to every activity the caller owns.
    """

    model_config = ConfigDict(extra="forbid")

    not_clearable = ("visibility",)

    visibility: activity_constants.ActivityVisibility | None = None


class ActivityEdit(core_partial_update.NotClearable, BaseModel):
    """Schema for partial (PATCH) updates to an activity.

    Every field is optional: only the fields present in the request body are
    applied (``exclude_unset``), and unknown fields are rejected
    (``extra="forbid"``). The activity id comes from the path, not the body.

    Attributes:
        description: Public activity description.
        private_notes: Private notes (owner only).
        name: Activity name.
        activity_type: The sport type.
        visibility: Who may see the activity.
        is_hidden: Whether the activity is hidden.
        excluded_from_thresholds: Whether no training threshold is detected from the activity. A leg takes it, and its
            multisport activity does not.
        gear_ids: The gear the activity was done with, replacing its gear; an empty list removes it.
        hide_start_time: Hide start time from others.
        hide_location: Hide location from others.
        hide_map: Hide map from others.
        hide_hr: Hide heart rate from others.
        hide_calories: Hide calories from others.
        hide_power: Hide power from others.
        hide_cadence: Hide cadence from others.
        hide_elevation: Hide elevation from others.
        hide_speed: Hide speed from others.
        hide_pace: Hide pace from others.
        hide_laps: Hide laps from others.
        hide_workout_sets_steps: Hide workout sets and steps.
        hide_gear: Hide gear from others.
        hide_photos: Hide photos from others.
        distance: Total distance in meters; ``0`` for an activity with none. Only an activity entered by hand takes it.
        start_time: When the activity started, with an offset. Only an activity entered by hand takes it.
        duration_seconds: How long the activity lasted, in seconds; at most one week. The server derives the end time
            from it. Only an activity entered by hand takes it.
        elevation_gain: Total elevation gain in meters. Only an activity entered by hand takes it.
        calories: Energy burned in kilocalories; the activity then keeps them instead of an estimate. Only an
            activity entered by hand takes it.
        workout_rpe: The athlete's perceived exertion, from 10 to 100; ``null`` clears it. Any activity takes it.
        workout_feeling: The athlete's feeling, from 0 to 100; ``null`` clears it. Any activity takes it.
    """

    not_clearable = (
        "name",
        "activity_type",
        "visibility",
        "is_hidden",
        "excluded_from_thresholds",
        "gear_ids",
        "hide_start_time",
        "hide_location",
        "hide_map",
        "hide_hr",
        "hide_calories",
        "hide_power",
        "hide_cadence",
        "hide_elevation",
        "hide_speed",
        "hide_pace",
        "hide_laps",
        "hide_workout_sets_steps",
        "hide_gear",
        "hide_photos",
        "distance",
        "start_time",
        "duration_seconds",
        "elevation_gain",
        "calories",
    )

    model_config = ConfigDict(extra="forbid")

    description: LongText | None = None
    private_notes: LongText | None = None
    name: ActivityName | None = None
    activity_type: activity_constants.ActivityType | None = None
    visibility: activity_constants.ActivityVisibility | None = None
    is_hidden: StrictBool | None = None
    excluded_from_thresholds: StrictBool | None = Field(
        default=None,
        description="Whether to leave the activity out of the detected training thresholds; refused for a multisport "
        "activity, whose legs take it",
    )
    gear_ids: list[uuid.UUID] | None = Field(
        default=None,
        max_length=activity_constants.MAX_GEARS_PER_ACTIVITY,
        description="The gear the activity was done with, at most one of each gear type its type may use; replaces "
        "its gear, and an empty list removes it",
    )
    hide_start_time: StrictBool | None = None
    hide_location: StrictBool | None = None
    hide_map: StrictBool | None = None
    hide_hr: StrictBool | None = None
    hide_calories: StrictBool | None = None
    hide_power: StrictBool | None = None
    hide_cadence: StrictBool | None = None
    hide_elevation: StrictBool | None = None
    hide_speed: StrictBool | None = None
    hide_pace: StrictBool | None = None
    hide_laps: StrictBool | None = None
    hide_workout_sets_steps: StrictBool | None = None
    hide_gear: StrictBool | None = None
    hide_photos: StrictBool | None = None
    distance: int | None = Field(
        default=None,
        ge=0,
        le=activity_constants.MAX_WHOLE,
        description="Total distance in meters; 0 for an activity with none",
    )
    start_time: core_types.RecordInstant | None = None
    duration_seconds: int | None = Field(
        default=None,
        ge=1,
        le=int(activity_constants.EFFORT_LOOKBACK.total_seconds()),
        description="How long the activity lasted, in seconds; at most one week",
    )
    elevation_gain: int | None = Field(
        default=None, ge=0, le=activity_constants.MAX_WHOLE, description="Total elevation gain in meters"
    )
    calories: int | None = Field(
        default=None, ge=0, le=activity_constants.MAX_WHOLE, description="Energy burned in kilocalories"
    )
    workout_rpe: int | None = Field(
        default=None,
        ge=10,
        le=100,
        description="Rate of perceived exertion score from 10 to 100; null clears it",
    )
    workout_feeling: int | None = Field(
        default=None, ge=0, le=100, description="Subjective feeling score from 0 to 100; null clears it"
    )

    @field_validator("activity_type")
    @classmethod
    def _refuse_multisport(
        cls, value: activity_constants.ActivityType | None
    ) -> activity_constants.ActivityType | None:
        """Refuse the multisport type, which the server gives an activity that has legs and no client sets.

        Args:
            value: The requested type, or None.

        Returns:
            The type, unchanged.

        Raises:
            ValueError: When the type is multisport.
        """
        if value is activity_constants.ActivityType.MULTISPORT:
            raise ValueError("The multisport type is set by the server, never by a client")
        return value


class ActivityChildPage[ItemT](core_pagination.Page[ItemT]):
    """One page of an activity's laps, workout sets or workout steps.

    Attributes:
        detail_locked: Whether the activity has rows that are left out because it is older than the days its owner's
            account sees in detail; the page is then empty.
    """

    detail_locked: bool = Field(
        default=False,
        description=(
            "Whether the activity has rows that are left out because it is older than the days its owner's account "
            "sees in detail; the page is then empty"
        ),
    )
