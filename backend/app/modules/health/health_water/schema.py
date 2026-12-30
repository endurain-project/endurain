"""Pydantic schemas for health water intake data.

This module defines the request/response schemas for water intake
tracking, including validation rules and source enumeration.
"""

import uuid
from datetime import date as datetime_date
from datetime import datetime
from typing import Annotated, ClassVar

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
)

import core.partial_update as core_partial_update
import core.types as core_types
import modules.health.health_data_sources.contracts as health_data_sources_contracts

#: The most water, in milliliters, one day can total.
MAX_WATER_ML = 20000

#: Water consumed in milliliters: not negative, and capped per entry.
WaterAmountMl = Annotated[StrictFloat, Field(ge=0, le=MAX_WATER_ML)]


class HealthWaterBase(BaseModel):
    """Base model for health water intake data.

    The date and the amount are declared by each subclass: required where a record must have them.
    """

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
        validate_assignment=True,
        use_enum_values=True,
    )


class HealthWaterWrite(HealthWaterBase):
    """Water fields a client writes: the date is bounded, which a stored row read back need not be."""

    date: core_types.RecordDate | None = Field(default=None, description="Calendar date of the water intake")


class HealthWaterCreate(HealthWaterWrite):
    """Schema for creating a new water intake record.

    The date is optional; ``service`` fills it in when the client sends none.
    """

    amount_ml: WaterAmountMl = Field(..., description="Water consumed in milliliters")


class HealthWaterRead(HealthWaterBase):
    """Schema for reading a water intake record.

    Attributes:
        source: Who wrote the record: ``manual``, ``client`` or the provider's name.
        data_source_id: The data source that wrote the record.
        id: Unique identifier for the water intake record.
        user_id: Foreign key reference to the user.
    """

    date: datetime_date | None = Field(default=None, description="Calendar date of the water intake")
    source: health_data_sources_contracts.RecordSource = "manual"
    data_source_id: uuid.UUID = Field(..., description="Data source that wrote the record, set by the server")
    id: uuid.UUID = Field(
        ...,
        description=("Unique identifier for the water intake record"),
    )
    amount_ml: WaterAmountMl | None = Field(default=None, description="Water consumed in milliliters")
    user_id: uuid.UUID = Field(
        ...,
        description="Foreign key reference to the user",
    )
    version: StrictInt = Field(default=1, ge=1, description="Optimistic-concurrency counter, also sent as the ETag")
    updated_at: datetime = Field(..., description="When the record last changed, set by the server")


class HealthWaterUpdate(core_partial_update.NotClearable, HealthWaterWrite):
    """Schema for the fields a PATCH changes on a water record.

    The record is named by the path, so the body carries neither an id nor an owner; only the
    fields present are changed.
    """

    not_clearable: ClassVar[tuple[str, ...]] = ("date", "amount_ml")

    amount_ml: WaterAmountMl | None = Field(default=None, description="Water consumed in milliliters")
