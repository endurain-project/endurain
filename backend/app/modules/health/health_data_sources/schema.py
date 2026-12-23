"""Pydantic request and response shapes for the sources of health data."""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, StringConstraints

import modules.health.health_data_sources.constants as health_data_sources_constants

#: The most data sources one order may name.
MAX_ORDERED_SOURCES = 50


def _distinct(ids: list[uuid.UUID]) -> list[uuid.UUID]:
    """Refuse a list that names a data source twice."""
    if len(set(ids)) != len(ids):
        raise ValueError("A data source can be listed only once")
    return ids


class HealthDataSourceRead(BaseModel):
    """A writer of the user's health records.

    Attributes:
        id: The data source.
        kind: Who writes with it.
        name: The user's label for a client source.
        api_key_id: The API key a client source writes with.
        created_at: When the source was created.
        version: Optimistic-concurrency counter, also sent as the ETag.
        updated_at: When the source last changed.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(..., description="Unique identifier of the data source")
    kind: health_data_sources_constants.DataSourceKind = Field(
        ..., description="Who writes: `manual` (the app), `garmin` (the Garmin Connect sync) or `client` (an API key)"
    )
    name: str | None = Field(..., description="Label the user gave a client source")
    api_key_id: uuid.UUID | None = Field(..., description="API key a client source writes with, if it still has one")
    created_at: datetime = Field(..., description="When the data source was created")
    version: StrictInt = Field(..., ge=1, description="Optimistic-concurrency counter, also sent as the ETag")
    updated_at: datetime = Field(..., description="When the data source last changed, set by the server")


class HealthDataSourceUpdate(BaseModel):
    """The fields a PATCH changes on a client data source; null clears either.

    Attributes:
        name: The user's label.
        api_key_id: One of the user's own API keys.
    """

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = Field(
        default=None, description="Label of the source; null removes it"
    )
    api_key_id: uuid.UUID | None = Field(
        default=None, description="One of your API keys, which writes with this source from now on; null removes it"
    )


class HealthSourcePriorityRead(BaseModel):
    """The order of a user's data sources for one metric.

    Attributes:
        metric: The metric the order applies to.
        data_source_ids: Every data source of the user, first wins.
        version: Optimistic-concurrency counter, also sent as the ETag.
    """

    metric: health_data_sources_constants.HealthMetric = Field(..., description="Metric the order applies to")
    data_source_ids: list[uuid.UUID] = Field(
        ..., description="All your data sources in order; a day's value is the first one's that has a record"
    )
    version: StrictInt = Field(..., ge=1, description="Optimistic-concurrency counter, also sent as the ETag")


class HealthSourcePriorityReplace(BaseModel):
    """The order a PUT saves for a metric.

    Attributes:
        data_source_ids: The user's data sources, first wins; empty for the default order.
    """

    model_config = ConfigDict(extra="forbid")

    data_source_ids: Annotated[list[uuid.UUID], AfterValidator(_distinct)] = Field(
        ...,
        max_length=MAX_ORDERED_SOURCES,
        description=(
            "Your data sources, first wins. A source left out follows the listed ones in the default order; "
            "an empty list restores the default order"
        ),
    )


class ArchivedDataSource(BaseModel):
    """A data source as a profile archive carries it: without the API key, which does not move between accounts.

    Attributes:
        id: The data source's id in the exporting account.
        kind: Who wrote with it.
        name: The user's label for a client source.
        created_at: When the source was created.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: health_data_sources_constants.DataSourceKind
    name: Annotated[str, StringConstraints(min_length=1, max_length=100)] | None = None
    created_at: AwareDatetime
