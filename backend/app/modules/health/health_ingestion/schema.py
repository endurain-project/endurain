"""The status of a health sync, and the batch an app or an API key imports."""

from collections.abc import Sequence
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

import core.job_status as core_job_status
import core.types as core_types
import modules.health.health_ingestion.constants as health_ingestion_constants
import modules.health.health_sleep.schema as health_sleep_schema
import modules.health.health_steps.schema as health_steps_schema
import modules.health.health_water.schema as health_water_schema
import modules.health.health_weight.schema as health_weight_schema


class HealthSyncStatus(core_job_status.JobStatusOpenFailure):
    """Where a queued health sync is. `error_code` is `too_many_requests` when it kept meeting the provider's limit.

    Attributes:
        kind: Always ``health_sync``.
        provider: The provider the data is read from.
        recent: Whether it is the scheduled pull of the recent days.
        retry_after: When a sync waiting for the provider's rate limit runs again.
        start_date: First day a range sync fetches.
        end_date: Last day a range sync fetches, inclusive.
    """

    kind: Literal["health_sync"]
    provider: str = Field(..., description="Provider the data is read from, such as `garmin`")
    recent: bool = Field(default=False, description="Whether this is the scheduled pull of the last days")
    retry_after: datetime | None = Field(
        default=None, description="When a sync waiting for the provider's rate limit runs again"
    )
    start_date: date | None = Field(
        default=None, description="First day a range sync fetches; null for the scheduled pull"
    )
    end_date: date | None = Field(
        default=None, description="Last day a range sync fetches, inclusive; null for the scheduled pull"
    )


class HealthSleepImportItem(health_sleep_schema.HealthSleepFields):
    """A night of an imported batch."""

    date: core_types.RecordDate = Field(..., description="Calendar date of the sleep session")
    sleep_stages: Sequence[health_sleep_schema.HealthSleepStageWrite] | None = Field(
        default=None,
        max_length=health_sleep_schema.MAX_SLEEP_STAGES,
        description=health_sleep_schema.SLEEP_STAGES_DESCRIPTION,
    )


class HealthStepsImportItem(health_steps_schema.HealthStepsBase):
    """A day's steps of an imported batch."""

    date: core_types.RecordDate = Field(..., description="Calendar date of the steps")
    steps: health_steps_schema.StepsCount = Field(..., description="Number of steps taken")


class HealthWeightImportItem(health_weight_schema.HealthWeightBase):
    """A day's weight of an imported batch."""

    date: core_types.RecordDate = Field(..., description="Calendar date of the measurement")
    weight_kg: health_weight_schema.WeightKg = Field(..., description="Weight in kilograms")


class HealthWaterImportItem(health_water_schema.HealthWaterBase):
    """A day's water of an imported batch."""

    date: core_types.RecordDate = Field(..., description="Calendar date of the water intake")
    amount_ml: health_water_schema.WaterAmountMl = Field(..., description="Water consumed in milliliters")


class HealthImportRequest(BaseModel):
    """Health records an app or an API key imports together, each day's record of a kind once.

    Attributes:
        origin_app: The app the records were read from, when the sender relays them for another.
        origin_name: The readable name of that app.
        sleep: The nights.
        steps: The daily steps.
        weight: The weight of each day.
        water: The daily water.
    """

    origin_app: core_types.OriginApp | None = Field(
        default=None,
        description="Package name or bundle id of the app the records were read from, when you relay them for another "
        "app. Each origin has a data source of its own.",
    )
    origin_name: core_types.AppName | None = Field(
        default=None, description="Readable name of that app. Only with `origin_app`."
    )
    sleep: list[HealthSleepImportItem] = Field(
        default_factory=list, max_length=health_ingestion_constants.MAX_IMPORT_DAYS, description="Nights, one per day"
    )
    steps: list[HealthStepsImportItem] = Field(
        default_factory=list,
        max_length=health_ingestion_constants.MAX_IMPORT_DAYS,
        description="Daily steps, one record per day",
    )
    weight: list[HealthWeightImportItem] = Field(
        default_factory=list,
        max_length=health_ingestion_constants.MAX_IMPORT_DAYS,
        description="Weight, one record per day",
    )
    water: list[HealthWaterImportItem] = Field(
        default_factory=list,
        max_length=health_ingestion_constants.MAX_IMPORT_DAYS,
        description="Daily water, one record per day",
    )

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _is_one_batch_of_days(self) -> HealthImportRequest:
        """Require at least one record, one record per day of a kind, and no more days than a batch covers.

        Returns:
            The validated batch.

        Raises:
            ValueError: When the batch breaks one of these rules, or names an origin without its id.
        """
        if self.origin_name is not None and self.origin_app is None:
            raise ValueError("origin_name is accepted only with origin_app")
        days: set[date] = set()
        for name, records in (
            ("sleep", self.sleep),
            ("steps", self.steps),
            ("weight", self.weight),
            ("water", self.water),
        ):
            of_kind = {record.date for record in records}
            if len(of_kind) != len(records):
                raise ValueError(f"{name} has more than one record for a day")
            days |= of_kind
        if not days:
            raise ValueError("The batch has no record")
        if len(days) > health_ingestion_constants.MAX_IMPORT_DAYS:
            raise ValueError(f"A batch covers at most {health_ingestion_constants.MAX_IMPORT_DAYS} days")
        return self


class HealthImportCounts(BaseModel):
    """What an import did with the records of one kind.

    Attributes:
        created: Records of a day the data source had none for.
        updated: Records that changed.
        unchanged: Records that already held what was sent.
    """

    created: StrictInt = Field(..., ge=0, description="Records of a day the data source had none for")
    updated: StrictInt = Field(..., ge=0, description="Records that changed")
    unchanged: StrictInt = Field(..., ge=0, description="Records that already held what was sent")


class HealthImportRead(BaseModel):
    """What an import did, per kind of record. It never holds a stored value.

    Attributes:
        sleep: The nights.
        steps: The daily steps.
        weight: The weight of each day.
        water: The daily water.
    """

    sleep: HealthImportCounts
    steps: HealthImportCounts
    weight: HealthImportCounts
    water: HealthImportCounts
