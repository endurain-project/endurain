"""What the record packages exchange with the data sources: who writes, and with which source."""

import uuid
from dataclasses import dataclass, field
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

import modules.auth.contracts as auth_contracts
import modules.health.health_data_sources.constants as health_data_sources_constants


def _not_a_kind(name: str) -> str:
    """Refuse a provider name a record stores for another kind of source.

    Raises:
        ValueError: When the name is that of a kind.
    """
    if name in {kind.value for kind in health_data_sources_constants.DataSourceKind}:
        raise ValueError("A provider cannot have the name of a kind of data source")
    return name


#: The name of a provider, such as ``garmin``.
ProviderName = Annotated[
    str,
    StringConstraints(pattern=health_data_sources_constants.RECORD_SOURCE_PATTERN),
    AfterValidator(_not_a_kind),
]

#: What a served record says of who wrote it.
RecordSource = Annotated[
    str,
    Field(
        description="Who wrote the record: `manual`, `client` (an app or an API key) or the name of the provider, such "
        "as `garmin`"
    ),
]


@dataclass(frozen=True)
class Writer:
    """Who is writing a health record, as the request's credential tells it.

    Attributes:
        user_id: The user the record belongs to.
        api_key_id: The API key the request used, or ``None`` for a session.
        app: The app of a session, or the name of the API key.
    """

    user_id: uuid.UUID
    api_key_id: uuid.UUID | None = None
    app: auth_contracts.ClientApp = field(default_factory=auth_contracts.ClientApp)


@dataclass(frozen=True)
class Origin:
    """The app a batch of health data was read from, as the sender claims it.

    Attributes:
        app: Its package name or bundle id.
        name: Its readable name.
    """

    app: str
    name: str | None = None


@dataclass(frozen=True)
class DataSourceRef:
    """The data source a record is written with.

    Attributes:
        id: The data source.
        kind: Its kind.
        provider: The provider whose sync writes with it, for the ``provider`` kind only.
    """

    id: uuid.UUID
    kind: health_data_sources_constants.DataSourceKind
    provider: str | None = None

    @property
    def source(self) -> str:
        """What a record stores as its ``source``: the provider's name, or else the kind."""
        return self.provider or self.kind.value


class SourcedImport(BaseModel):
    """The provenance of a record the server writes itself, for the kinds a user has one of per day and source.

    Only a profile import reads it, to find the data source to store an archived record with. The writer's data source
    decides what the record stores, so a dump leaves both fields out.

    Attributes:
        source: The ``source`` of an archived record; ``manual`` when it has none.
        data_source_id: The data source an archived record had in the exporting account.
    """

    source: Annotated[str, StringConstraints(pattern=health_data_sources_constants.RECORD_SOURCE_PATTERN)] = Field(
        default=health_data_sources_constants.DataSourceKind.MANUAL.value,
        exclude=True,
        description="Who wrote an archived record: manual, client or the provider's name",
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
