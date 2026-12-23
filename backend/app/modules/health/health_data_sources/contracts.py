"""What the record packages exchange with the data sources: who writes, and with which source."""

import uuid
from dataclasses import dataclass

from pydantic import BaseModel, Field

import modules.health.health_data_sources.constants as health_data_sources_constants


@dataclass(frozen=True)
class Writer:
    """Who is writing a health record, as the request's credential tells it.

    Attributes:
        user_id: The user the record belongs to.
        api_key_id: The API key the request used, or ``None`` for a session.
    """

    user_id: uuid.UUID
    api_key_id: uuid.UUID | None


@dataclass(frozen=True)
class DataSourceRef:
    """The data source a record is written with.

    Attributes:
        id: The data source.
        kind: Its kind, which a record stores as its ``source``.
    """

    id: uuid.UUID
    kind: health_data_sources_constants.DataSourceKind


class SourcedImport(BaseModel):
    """The provenance of a record the server writes itself, for the kinds a user has one of per day and source.

    Attributes:
        source: The kind of the data source the record came from; ``manual`` when none is given.
        data_source_id: The data source an archived record had in the exporting account. Only a profile import reads
            it, to find the source to store the record with, so a dump leaves it out.
    """

    source: health_data_sources_constants.DataSourceKind = Field(
        default=health_data_sources_constants.DataSourceKind.MANUAL,
        validate_default=True,
        description="Kind of the data source the record came from",
    )
    data_source_id: uuid.UUID | None = Field(
        default=None, exclude=True, description="Data source of an archived record, in the exporting account"
    )


@dataclass(frozen=True)
class SavedPriority:
    """A user's saved order of data sources for a metric.

    Attributes:
        metric: The metric the order applies to.
        data_source_ids: The order as saved; empty for the default order.
        version: The row's optimistic-concurrency counter.
    """

    metric: health_data_sources_constants.HealthMetric
    data_source_ids: tuple[uuid.UUID, ...]
    version: int
