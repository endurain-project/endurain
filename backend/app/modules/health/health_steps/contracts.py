"""The steps records the server writes itself, with the provenance (``source``) a client never sets.

Every server-side writer of ``source`` takes one of these shapes; none is a request or response body.
"""

from typing import ClassVar

from pydantic import Field

import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_steps.schema as health_steps_schema


class HealthStepsImport(health_data_sources_contracts.SourcedImport, health_steps_schema.HealthStepsCreate):
    """Steps record written by the server itself: a provider sync or a profile import.

    Unlike :class:`HealthStepsCreate` it carries the provenance, which a client never sets. Every
    server-side writer of ``source`` takes ``Health<Kind>Import`` (create) or ``Health<Kind>ImportUpdate``.
    """


class HealthStepsImportUpdate(health_steps_schema.HealthStepsUpdate):
    """Fields a provider sync or a profile import changes on a steps record, provenance included.

    Attributes:
        source (Source | None): The source the record came from.
    """

    not_clearable: ClassVar[tuple[str, ...]] = (*health_steps_schema.HealthStepsUpdate.not_clearable, "source")

    source: health_steps_schema.Source | None = Field(default=None, description="Source of the steps data")
