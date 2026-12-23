"""What the record packages exchange with the data sources: who writes, and with which source."""

import uuid
from dataclasses import dataclass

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
