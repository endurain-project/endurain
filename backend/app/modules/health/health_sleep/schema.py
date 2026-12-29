"""Pydantic request and response shapes for health sleep records."""

import uuid
from collections.abc import Sequence
from datetime import date as datetime_date
from datetime import datetime
from enum import Enum, StrEnum
from typing import Annotated, ClassVar

from pydantic import (
    AliasChoices,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    TypeAdapter,
    field_serializer,
    model_validator,
)

import core.partial_update as core_partial_update
import core.timezone as core_timezone
import core.types as core_types
import modules.health.health_data_sources.contracts as health_data_sources_contracts
from core.stored_enum import StoredStrEnum

_DATETIME = TypeAdapter(datetime)

#: The largest magnitude a ``Numeric(10, 2)`` column holds.
_NUMERIC_10_2_MAX = 99_999_999.99

_LOCAL_START_DESCRIPTION = (
    "Wall-clock time the sleep started in the athlete's own zone, sent without a UTC offset. "
    "The server keeps the reading as given and does not convert it."
)
_LOCAL_END_DESCRIPTION = (
    "Wall-clock time the sleep ended in the athlete's own zone, sent without a UTC offset. "
    "The server keeps the reading as given and does not convert it."
)


class SleepStageType(StoredStrEnum):
    """The stages of a sleep session; ``stored`` is the number kept in the sleep stages.

    Attributes:
        DEEP: Deep sleep, characterized by slow brain waves and muscle relaxation.
        LIGHT: Light sleep, the transition between wakefulness and deep sleep.
        REM: Rapid Eye Movement sleep, associated with vivid dreams and mental activity.
        AWAKE: Awake, the stage when the person is conscious and not sleeping.
    """

    DEEP = ("deep", 0)
    LIGHT = ("light", 1)
    REM = ("rem", 2)
    AWAKE = ("awake", 3)


#: The stage type of a stored row or a profile archive, which hand over the stored number. A client writes the plain
#: enum, which refuses the number.
StoredSleepStageType = Annotated[SleepStageType, BeforeValidator(SleepStageType.accept_stored)]


class HRVStatus(Enum):
    """Enum representing the Heart Rate Variability (HRV) status classification.

    Attributes:
        BALANCED: Indicates healthy HRV levels with good cardiovascular autonomic balance.
        UNBALANCED: Indicates HRV levels showing some autonomic imbalance or stress.
        LOW: Indicates HRV levels that are lower than optimal, suggesting fatigue or overtraining.
        POOR: Indicates critically low HRV levels, suggesting significant stress, illness, or recovery issues.
    """

    BALANCED = "BALANCED"
    UNBALANCED = "UNBALANCED"
    LOW = "LOW"
    POOR = "POOR"


class SleepScore(Enum):
    """Enumeration of sleep quality score levels.

    Attributes:
        EXCELLENT (str): Represents excellent sleep quality.
        GOOD (str): Represents good sleep quality.
        FAIR (str): Represents fair sleep quality.
        POOR (str): Represents poor sleep quality.
    """

    EXCELLENT = "EXCELLENT"
    GOOD = "GOOD"
    FAIR = "FAIR"
    POOR = "POOR"


class SleepScoreOrigin(StrEnum):
    """Who computed the scores of a sleep record.

    Attributes:
        PROVIDER: The source that wrote the record: a provider, an app or an API key.
        ENDURAIN: Endurain, from the record's durations, stages, awakenings and stress.
    """

    PROVIDER = "provider"
    ENDURAIN = "endurain"


#: The most stages a sleep record holds: one per minute of a day. The stages are contiguous intervals of one sleep
#: session, which ends within the day its record is dated; Garmin Connect reports them in whole minutes, the finest
#: granularity any producer here (the provider sync, a profile import, the form, a client) writes, and a night has
#: some dozens. The bound also keeps what a create echoes under ``core.idempotency.MAX_STORED_BODY``.
MAX_SLEEP_STAGES = 24 * 60

#: The description of a sleep record's stages field, which states its bound.
SLEEP_STAGES_DESCRIPTION = (
    f"List of sleep stages, at most {MAX_SLEEP_STAGES}: one per minute of a day, the finest granularity of a stage"
)


class HealthSleepStage(BaseModel):
    """Represents a sleep stage with timing and duration information.

    This model captures details about individual sleep stages within a sleep session,
    including the type of stage, when it occurred, and how long it lasted.

    Attributes:
        stage_type: The classification of the sleep stage (e.g., light, deep, REM).
        start_time_gmt: The beginning timestamp of the sleep stage in GMT timezone.
        end_time_gmt: The ending timestamp of the sleep stage in GMT timezone.
        duration_seconds: The length of the sleep stage in seconds. Must be non-negative.
    """

    stage_type: StoredSleepStageType | None = Field(default=None, description="Type of sleep stage")
    # Written as ISO 8601 text by ``serialize_time``, so the published schema names the format, which bounds its length.
    start_time_gmt: datetime | None = Field(
        default=None, description="Start time of the stage in GMT", json_schema_extra={"format": "date-time"}
    )
    end_time_gmt: datetime | None = Field(
        default=None, description="End time of the stage in GMT", json_schema_extra={"format": "date-time"}
    )
    duration_seconds: StrictInt | None = Field(
        default=None, ge=0, le=core_types.INT32_MAX, description="Duration of the stage in seconds"
    )

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
        validate_assignment=True,
    )

    @field_serializer("start_time_gmt", "end_time_gmt")
    def serialize_time(self, value: datetime | None) -> str | None:
        """Dump a stage time as ISO 8601 text in every mode, as the JSON column that stores the stages requires.

        Args:
            value: The time, or ``None``.

        Returns:
            The time as the API writes it in JSON, or ``None``.
        """
        return None if value is None else _DATETIME.dump_python(value, mode="json")


class HealthSleepCore(BaseModel):
    """Pydantic model representing the sleep fields every sleep schema shares, without the sleep stages.

    This model defines the structure and validation rules for sleep-related health metrics,
    including sleep duration, quality scores, heart rate variability, oxygen saturation,
    respiration rates, and sleep stages. The date is declared by each subclass: required where a record must have one.

    Attributes:
        sleep_start_time_gmt (datetime | None): Start time of sleep in GMT.
        sleep_end_time_gmt (datetime | None): End time of sleep in GMT.
        sleep_start_time_local (datetime | None): Clock time the sleep started at, without a UTC offset.
        sleep_end_time_local (datetime | None): Clock time the sleep ended at, without a UTC offset.
        total_sleep_seconds (StrictInt | None): Total duration of sleep in seconds (>= 0).
        nap_time_seconds (StrictInt | None): Duration of naps in seconds (>= 0).
        unmeasurable_sleep_seconds (StrictInt | None): Unmeasurable sleep duration in seconds (>= 0).
        deep_sleep_seconds (StrictInt | None): Duration of deep sleep in seconds (>= 0).
        light_sleep_seconds (StrictInt | None): Duration of light sleep in seconds (>= 0).
        rem_sleep_seconds (StrictInt | None): Duration of REM sleep in seconds (>= 0).
        awake_sleep_seconds (StrictInt | None): Duration of awake time in seconds (>= 0).
        avg_heart_rate (StrictInt | None): Average heart rate during sleep (20-220 bpm).
        min_heart_rate (StrictInt | None): Minimum heart rate during sleep (20-220 bpm).
        max_heart_rate (StrictInt | None): Maximum heart rate during sleep (20-220 bpm).
        avg_spo2_percent (StrictFloat | None): Average SpO2 oxygen saturation percentage (70-100%).
        lowest_spo2_percent (StrictInt | None): Lowest SpO2 reading during sleep (70-100%).
        highest_spo2_percent (StrictInt | None): Highest SpO2 reading during sleep (70-100%).
        avg_respiration (StrictFloat | None): Average respiration rate (0-100 breaths per minute).
        lowest_respiration (StrictFloat | None): Lowest respiration rate (0-100 breaths per minute).
        highest_respiration (StrictFloat | None): Highest respiration rate (0-100 breaths per minute).
        avg_stress_level (StrictInt | None): Average stress level (0-100).
        awake_count (StrictInt | None): Number of times awake during sleep (>= 0).
        restless_moments_count (StrictInt | None): Number of restless moments during sleep (>= 0).
        sleep_score_overall (StrictInt | None): Overall sleep score (0-100).
        sleep_score_duration (SleepScore | None): Sleep duration score.
        sleep_score_quality (SleepScore | None): Sleep quality score.
        sleep_stages (list[SleepStage] | None): List of sleep stages.
        hrv_status (HRVStatus | None): Heart rate variability status.
        overnight_hrv_ms (StrictFloat | None): Average overnight heart rate variability, as rMSSD (1-300 ms).
        overnight_hrv_sdnn_ms (StrictFloat | None): The same as SDNN, for a source without rMSSD (1-500 ms).
        resting_heart_rate (StrictInt | None): Resting heart rate (20-220 bpm).
        avg_skin_temp_deviation (StrictFloat | None): Average skin temperature deviation.
        avg_skin_temp_celsius (StrictFloat | None): Average absolute skin temperature (20-45 degrees Celsius).
        awake_count_score (SleepScore | None): Awake count score.
        rem_percentage_score (SleepScore | None): REM percentage score.
        deep_percentage_score (SleepScore | None): Deep sleep percentage score.
        light_percentage_score (SleepScore | None): Light sleep percentage score.
        avg_sleep_stress (StrictInt | None): Average sleep stress (0-100).
        sleep_stress_score (SleepScore | None): Sleep stress score.

    Model Configuration:
        - Allows population from ORM attributes
        - Forbids extra fields
        - Validates on assignment
        - Uses enum values in serialization

    Validators:
        validate_sleep_times: Ensures sleep start time is before sleep end time
                             for both GMT and local time zones.
    """

    sleep_start_time_gmt: datetime | None = Field(default=None, description="Start time of sleep in GMT")
    sleep_end_time_gmt: datetime | None = Field(default=None, description="End time of sleep in GMT")
    sleep_start_time_local: datetime | None = Field(default=None, description=_LOCAL_START_DESCRIPTION)
    sleep_end_time_local: datetime | None = Field(default=None, description=_LOCAL_END_DESCRIPTION)
    total_sleep_seconds: StrictInt | None = Field(
        default=None, ge=0, le=core_types.INT32_MAX, description="Total duration of sleep in seconds"
    )
    nap_time_seconds: StrictInt | None = Field(
        default=None, ge=0, le=core_types.INT32_MAX, description="Duration of naps in seconds"
    )
    unmeasurable_sleep_seconds: StrictInt | None = Field(
        default=None, ge=0, le=core_types.INT32_MAX, description="Unmeasurable sleep duration in seconds"
    )
    deep_sleep_seconds: StrictInt | None = Field(
        default=None, ge=0, le=core_types.INT32_MAX, description="Duration of deep sleep in seconds"
    )
    light_sleep_seconds: StrictInt | None = Field(
        default=None, ge=0, le=core_types.INT32_MAX, description="Duration of light sleep in seconds"
    )
    rem_sleep_seconds: StrictInt | None = Field(
        default=None, ge=0, le=core_types.INT32_MAX, description="Duration of REM sleep in seconds"
    )
    awake_sleep_seconds: StrictInt | None = Field(
        default=None, ge=0, le=core_types.INT32_MAX, description="Duration of awake time in seconds"
    )
    avg_heart_rate: StrictInt | None = Field(
        default=None, ge=20, le=220, description="Average heart rate during sleep in beats per minute"
    )
    min_heart_rate: StrictInt | None = Field(
        default=None, ge=20, le=220, description="Minimum heart rate during sleep in beats per minute"
    )
    max_heart_rate: StrictInt | None = Field(
        default=None, ge=20, le=220, description="Maximum heart rate during sleep in beats per minute"
    )
    avg_spo2_percent: StrictFloat | None = Field(
        default=None,
        ge=70,
        le=100,
        description="Average SpO2 oxygen saturation as a percentage (70-100), kept with one decimal",
    )
    lowest_spo2_percent: StrictInt | None = Field(
        default=None, ge=70, le=100, description="Lowest SpO2 reading during sleep as a percentage (70-100)"
    )
    highest_spo2_percent: StrictInt | None = Field(
        default=None, ge=70, le=100, description="Highest SpO2 reading during sleep as a percentage (70-100)"
    )
    avg_respiration: StrictFloat | None = Field(
        default=None, ge=0, le=100, description="Average respiration rate in breaths per minute"
    )
    lowest_respiration: StrictFloat | None = Field(
        default=None, ge=0, le=100, description="Lowest respiration rate in breaths per minute"
    )
    highest_respiration: StrictFloat | None = Field(
        default=None, ge=0, le=100, description="Highest respiration rate in breaths per minute"
    )
    avg_stress_level: StrictInt | None = Field(
        default=None, ge=0, le=100, description="Average stress level, a score from 0 to 100"
    )
    awake_count: StrictInt | None = Field(
        default=None, ge=0, le=core_types.INT32_MAX, description="Number of times awake during sleep"
    )
    restless_moments_count: StrictInt | None = Field(
        default=None, ge=0, le=core_types.INT32_MAX, description="Number of restless moments during sleep"
    )
    sleep_score_overall: StrictInt | None = Field(default=None, ge=0, le=100, description="Overall sleep score (0-100)")
    sleep_score_duration: SleepScore | None = Field(default=None, description="Sleep duration score")
    sleep_score_quality: SleepScore | None = Field(default=None, description="Sleep quality score")
    hrv_status: HRVStatus | None = Field(default=None, description="Heart rate variability status")
    overnight_hrv_ms: StrictFloat | None = Field(
        default=None,
        ge=1,
        le=300,
        description="Average heart rate variability of the night as rMSSD, never SDNN, in milliseconds",
    )
    overnight_hrv_sdnn_ms: StrictFloat | None = Field(
        default=None,
        ge=1,
        le=500,
        description="Average heart rate variability of the night as SDNN in milliseconds, from a source that does not "
        "report rMSSD; never a converted value",
    )
    resting_heart_rate: StrictInt | None = Field(
        default=None, ge=20, le=220, description="Resting heart rate in beats per minute"
    )
    avg_skin_temp_deviation: StrictFloat | None = Field(
        default=None,
        ge=-_NUMERIC_10_2_MAX,
        le=_NUMERIC_10_2_MAX,
        description="Average skin temperature deviation from the baseline in degrees Celsius",
    )
    avg_skin_temp_celsius: StrictFloat | None = Field(
        default=None, ge=20, le=45, description="Average absolute skin temperature during sleep in degrees Celsius"
    )
    awake_count_score: SleepScore | None = Field(default=None, description="Awake count score")
    rem_percentage_score: SleepScore | None = Field(default=None, description="REM percentage score")
    deep_percentage_score: SleepScore | None = Field(default=None, description="Deep sleep percentage score")
    light_percentage_score: SleepScore | None = Field(default=None, description="Light sleep percentage score")
    avg_sleep_stress: StrictInt | None = Field(
        default=None, ge=0, le=100, description="Average sleep stress, a score from 0 to 100"
    )
    sleep_stress_score: SleepScore | None = Field(default=None, description="Sleep stress score")

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
        validate_assignment=True,
        use_enum_values=True,
    )

    @model_validator(mode="after")
    def validate_sleep_times(self) -> HealthSleepCore:
        """Validate sleep start < end, in GMT, or in local time for a night whose GMT times are not both known."""
        if not starts_before_it_ends(self):
            in_gmt = self.sleep_start_time_gmt is not None and self.sleep_end_time_gmt is not None
            raise ValueError(
                "Sleep start time must be before sleep end time"
                if in_gmt
                else "Sleep start time (local) must be before sleep end time (local)"
            )
        return self


def time_span(sleep: HealthSleepCore) -> tuple[datetime, datetime] | None:
    """Return the start and the end of a night, comparable with each other.

    The GMT times come first. The local ones are clock times, which on a night across time zones can end before they
    start, so they count only when the GMT ones are not both known. A time without an offset is read as UTC.

    Args:
        sleep: The night.

    Returns:
        The start and the end, or ``None`` when the night has neither pair.
    """
    for start, end in (
        (sleep.sleep_start_time_gmt, sleep.sleep_end_time_gmt),
        (sleep.sleep_start_time_local, sleep.sleep_end_time_local),
    ):
        if start is not None and end is not None:
            return core_timezone.to_utc_aware(start), core_timezone.to_utc_aware(end)
    return None


def starts_before_it_ends(sleep: HealthSleepCore) -> bool:
    """Tell whether a night's start is before its end, where it has both.

    Args:
        sleep: The night.

    Returns:
        ``False`` for a night that starts at or after its end.
    """
    span = time_span(sleep)
    return span is None or span[0] < span[1]


class HealthSleepBase(HealthSleepCore):
    """The sleep fields with the sleep stages, the base of every schema that carries them.

    Attributes:
        date (datetime_date | None): Calendar date of the sleep session.
        sleep_stages (list[HealthSleepStage] | None): List of sleep stages.
    """

    date: datetime_date | None = Field(default=None, description="Calendar date of the sleep session")
    sleep_stages: Sequence[HealthSleepStage] | None = Field(
        default=None, max_length=MAX_SLEEP_STAGES, description=SLEEP_STAGES_DESCRIPTION
    )


class HealthSleepStageWrite(HealthSleepStage):
    """A sleep stage a client writes.

    Its times carry a UTC offset and are bounded, which a stored stage read back need not be.
    """

    stage_type: SleepStageType | None = Field(default=None, description="Type of sleep stage")
    start_time_gmt: core_types.RecordInstant | None = Field(
        default=None, description="Start time of the stage, with a UTC offset"
    )
    end_time_gmt: core_types.RecordInstant | None = Field(
        default=None, description="End time of the stage, with a UTC offset"
    )


class HealthSleepFields(HealthSleepCore):
    """Sleep fields a client writes, without the date.

    The times are bounded, which a stored row read back need not be.
    """

    sleep_start_time_gmt: core_types.RecordInstant | None = Field(
        default=None, description="Start time of sleep as an instant, with a UTC offset"
    )
    sleep_end_time_gmt: core_types.RecordInstant | None = Field(
        default=None, description="End time of sleep as an instant, with a UTC offset"
    )
    sleep_start_time_local: core_types.RecordLocalDateTime | None = Field(
        default=None, description=_LOCAL_START_DESCRIPTION
    )
    sleep_end_time_local: core_types.RecordLocalDateTime | None = Field(
        default=None, description=_LOCAL_END_DESCRIPTION
    )


class HealthSleepWrite(HealthSleepFields):
    """Sleep fields a client writes, with a bounded date."""

    date: core_types.RecordDate | None = Field(default=None, description="Calendar date of the sleep session")


class HealthSleepCreate(HealthSleepWrite):
    """Schema for creating a health sleep record.

    The date is optional; ``service`` fills it in when the client sends none.
    """

    sleep_stages: Sequence[HealthSleepStageWrite] | None = Field(
        default=None, max_length=MAX_SLEEP_STAGES, description=SLEEP_STAGES_DESCRIPTION
    )


class HealthSleepIdentity(HealthSleepCore):
    """The stored identity and provenance every sleep read carries, with the sleep fields but not the stages.

    Attributes:
        date (datetime_date | None): Calendar date of the sleep session.
        sleep_score_origin (SleepScoreOrigin | None): Who computed the scores, set by the server.
        garminconnect_sleep_id (StrictStr | None): Garmin Connect sleep record ID.
        source (str): Who wrote the record: ``manual``, ``client`` or the provider's name.
        data_source_id (uuid.UUID): The data source that wrote the record.
        user_id (uuid.UUID): Foreign key reference to the user.
        id (uuid.UUID): Unique identifier for the sleep record to update or retrieve.
        version (StrictInt): Optimistic-concurrency counter, also sent as the ETag.
    """

    date: datetime_date | None = Field(default=None, description="Calendar date of the sleep session")
    sleep_score_origin: SleepScoreOrigin | None = Field(
        default=None,
        description="Who computed the sleep scores: `provider`, the source that wrote the record, or `endurain`; null "
        "without a score",
    )
    garminconnect_sleep_id: StrictStr | None = Field(
        default=None, min_length=1, description="Garmin Connect sleep record ID"
    )
    source: health_data_sources_contracts.RecordSource = "manual"
    data_source_id: uuid.UUID = Field(..., description="Data source that wrote the record, set by the server")
    id: uuid.UUID = Field(..., description="Unique identifier for the sleep record to update")
    user_id: uuid.UUID = Field(..., description="Foreign key reference to the user")
    version: StrictInt = Field(default=1, ge=1, description="Optimistic-concurrency counter, also sent as the ETag")
    updated_at: datetime = Field(..., description="When the record last changed, set by the server")


class HealthSleepRead(HealthSleepIdentity, HealthSleepBase):
    """Read schema for a health sleep record, with its sleep stages."""


def _has_stages(value: object) -> bool:
    """Tell whether a stored list of sleep stages holds at least one stage.

    Args:
        value: The stages, or ``None``; a flag already computed passes through.

    Returns:
        ``True`` when there is at least one stage.
    """
    return value if isinstance(value, bool) else bool(value)


class HealthSleepListItem(HealthSleepIdentity):
    """A sleep record as the list returns it: no stages, only whether the record has any.

    The stages are on ``GET /health/sleep/{health_sleep_id}``.

    Attributes:
        has_sleep_stages (bool): Whether the record has at least one sleep stage. Read from a stored row's
            ``sleep_stages``.
    """

    has_sleep_stages: Annotated[bool, BeforeValidator(_has_stages)] = Field(
        validation_alias=AliasChoices("has_sleep_stages", "sleep_stages"),
        description="Whether the record has at least one sleep stage; the stages are on the record itself",
    )


class HealthSleepUpdate(core_partial_update.NotClearable, HealthSleepWrite):
    """Schema for the fields a PATCH changes on a sleep record.

    The record is named by the path, so the body carries neither an id nor an owner; only the
    fields present are changed.
    """

    not_clearable: ClassVar[tuple[str, ...]] = ("date",)

    sleep_stages: Sequence[HealthSleepStageWrite] | None = Field(
        default=None, max_length=MAX_SLEEP_STAGES, description=SLEEP_STAGES_DESCRIPTION
    )
