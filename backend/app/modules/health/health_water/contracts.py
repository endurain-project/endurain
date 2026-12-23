"""The water intake records the server writes itself, with the provenance (``source``) a client never sets.

Every server-side writer of ``source`` takes one of these shapes; none is a request or response body.
"""

from typing import ClassVar

from pydantic import Field

import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_water.schema as health_water_schema


class HealthWaterImport(health_data_sources_contracts.SourcedImport, health_water_schema.HealthWaterCreate):
    """Water record written by the server itself: a profile import.

    Unlike :class:`HealthWaterCreate` it carries the provenance, which a client never sets. Every
    server-side writer of ``source`` takes ``Health<Kind>Import`` (create) or ``Health<Kind>ImportUpdate``.
    """


class HealthWaterImportUpdate(health_water_schema.HealthWaterUpdate):
    """Fields a profile import changes on a water record, provenance included.

    Attributes:
        source: The source the record came from.
    """

    not_clearable: ClassVar[tuple[str, ...]] = (*health_water_schema.HealthWaterUpdate.not_clearable, "source")

    source: health_water_schema.Source | None = Field(default=None, description="Source of the water intake data")
