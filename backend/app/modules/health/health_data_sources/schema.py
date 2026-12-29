"""Pydantic request and response shapes for the sources of health data."""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StringConstraints,
    model_validator,
)

import core.types as core_types
import modules.auth.client_apps.contracts as client_apps_contracts
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.contracts as health_data_sources_contracts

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
        provider: The provider whose sync writes with a provider source.
        name: The user's label of a client source.
        api_key_id: The API key a client source writes with.
        app_id: The app a client source belongs to.
        app_name: The name the app gave itself; without an ``app_id``, the name the API key had.
        origin_app: The app the data was read from.
        origin_name: Its readable name.
        created_at: When the source was created.
        version: Optimistic-concurrency counter, also sent as the ETag.
        updated_at: When the source last changed.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(..., description="Unique identifier of the data source")
    kind: health_data_sources_constants.DataSourceKind = Field(
        ...,
        description="Who writes: `manual` (you, in Endurain's own apps), `provider` (a provider's sync) or `client` "
        "(another app, or an API key)",
    )
    provider: str | None = Field(
        ..., description="Name of the provider whose sync writes, such as `garmin`; null for the other kinds"
    )
    name: str | None = Field(..., description="Label you gave a client source; null when you gave none")
    api_key_id: uuid.UUID | None = Field(..., description="API key a client source writes with, if it still has one")
    app_id: str | None = Field(
        ..., description="Reverse-domain name of the app a client source belongs to, as the app claims it"
    )
    app_name: str | None = Field(
        ...,
        description="Name the app gave itself, unverified; without an `app_id`, the name the API key had when the "
        "source was created",
    )
    origin_app: str | None = Field(
        ..., description="Package name or bundle id of the app the data was read from, as the sender claims it"
    )
    origin_name: str | None = Field(..., description="Readable name of the origin app")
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
        provider: The provider whose sync wrote with a provider source.
        name: The user's label of a client source.
        app_id: The app a client source belongs to.
        app_name: The name the app gave itself; without an ``app_id``, the name the API key had.
        origin_app: The app the data was read from.
        origin_name: Its readable name.
        created_at: When the source was created.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: health_data_sources_constants.DataSourceKind
    provider: health_data_sources_contracts.ProviderName | None = None
    name: Annotated[str, StringConstraints(min_length=1, max_length=100)] | None = None
    app_id: client_apps_contracts.AppId | None = None
    app_name: Annotated[str, StringConstraints(min_length=1, max_length=100)] | None = None
    origin_app: core_types.OriginApp | None = None
    origin_name: core_types.AppName | None = None
    created_at: AwareDatetime

    @model_validator(mode="after")
    def _kind_needs_its_provider(self) -> ArchivedDataSource:
        """Refuse a provider source without its provider, and any other source with one.

        Returns:
            The validated data source.

        Raises:
            ValueError: When the kind and the provider do not fit.
        """
        if (self.kind is health_data_sources_constants.DataSourceKind.PROVIDER) != (self.provider is not None):
            raise ValueError("Only a provider source names its provider, and it always does")
        return self
