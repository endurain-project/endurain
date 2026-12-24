"""Pydantic request and response shapes for health steps records."""

import uuid
from datetime import date as datetime_date
from datetime import datetime
from enum import Enum
from typing import Annotated, ClassVar

from pydantic import BaseModel, ConfigDict, Field, StrictInt

import core.partial_update as core_partial_update
import core.types as core_types

#: A step count: a non-negative 32-bit integer.
StepsCount = Annotated[StrictInt, Field(ge=0, le=core_types.INT32_MAX)]


class Source(Enum):
    """An enumeration representing supported sources for the application.

    Members:
        MANUAL: Manually entered data
        GARMIN: Garmin health data source
        CLIENT: Data an API key wrote
    """

    MANUAL = "manual"
    GARMIN = "garmin"
    CLIENT = "client"


class HealthStepsBase(BaseModel):
    """Base model for health steps data.

    Represents the core attributes of a user's step count record, including the user reference,
    date of the record and number of steps taken.

    Attributes:
        date (datetime_date | None): Calendar date of the steps record. Optional field.
        steps (StrictInt | None): Number of steps taken. Must be a non-negative integer. Optional field.

    Configuration:
        - from_attributes: Allows model to be populated from ORM objects.
        - extra: Forbids any extra fields not defined in the model.
        - validate_assignment: Validates field values when assigned after model creation.
        - use_enum_values: Uses enum values instead of enum objects in serialization.
    """

    date: datetime_date | None = Field(default=None, description="Calendar date of the steps")

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
        validate_assignment=True,
        use_enum_values=True,
    )


class HealthStepsWrite(HealthStepsBase):
    """Steps fields a client writes: the date is bounded, which a stored row read back need not be."""

    date: core_types.RecordDate | None = Field(default=None, description="Calendar date of the steps")


class HealthStepsCreate(HealthStepsWrite):
    """Schema for creating a health steps record.

    The date is optional; ``service`` fills it in when the client sends none.
    """

    steps: StepsCount = Field(..., description="Number of steps taken")


class HealthStepsRead(HealthStepsBase):
    """Schema for reading health steps records.

    Extends the base health steps schema with an identifier field for retrieving
    or referencing existing steps records in the database.

    Attributes:
        source (Source): Kind of the data source: manual entry, Garmin Connect or an API key.
        data_source_id (uuid.UUID): The data source that wrote the record. Required field.
        id (uuid.UUID): Unique identifier for the steps record to update. Required field.
        user_id (uuid.UUID): Foreign key reference to the user. Required field.
    """

    source: Source = Field(default=Source.MANUAL, validate_default=True, description="Kind of the data source")
    data_source_id: uuid.UUID = Field(..., description="Data source that wrote the record, set by the server")
    id: uuid.UUID = Field(..., description="Unique identifier for the steps record to update")
    steps: StepsCount | None = Field(default=None, description="Number of steps taken")
    user_id: uuid.UUID = Field(..., description="Foreign key reference to the user")
    version: StrictInt = Field(default=1, ge=1, description="Optimistic-concurrency counter, also sent as the ETag")
    updated_at: datetime = Field(..., description="When the record last changed, set by the server")


class HealthStepsUpdate(core_partial_update.NotClearable, HealthStepsWrite):
    """Schema for the fields a PATCH changes on a steps record.

    The record is named by the path, so the body carries neither an id nor an owner; only the
    fields present are changed.
    """

    not_clearable: ClassVar[tuple[str, ...]] = ("date", "steps")

    steps: StepsCount | None = Field(default=None, description="Number of steps taken")
