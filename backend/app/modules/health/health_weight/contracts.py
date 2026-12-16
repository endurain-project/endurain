"""The weight records the server writes itself, with the provenance (``source``) a client never sets.

Every server-side writer of ``source`` takes one of these shapes; none is a request or response body.
"""

from typing import ClassVar

from pydantic import Field

import modules.health.health_weight.schema as health_weight_schema


class HealthWeightImport(health_weight_schema.HealthWeightCreate):
    """Weight record written by the server itself: a provider sync or a profile import.

    Unlike :class:`HealthWeightCreate` it carries the provenance, which a client never sets. Every
    server-side writer of ``source`` takes ``Health<Kind>Import`` (create) or ``Health<Kind>ImportUpdate``.

    Attributes:
        source (Source): The source the record came from; ``manual`` when none is given.
    """

    source: health_weight_schema.Source = Field(
        default=health_weight_schema.Source.MANUAL, validate_default=True, description="Source of the weight data"
    )


class HealthWeightImportUpdate(health_weight_schema.HealthWeightUpdate):
    """Fields a provider sync or a profile import changes on a weight record, provenance included.

    Attributes:
        source (Source | None): The source the record came from.
    """

    not_clearable: ClassVar[tuple[str, ...]] = (*health_weight_schema.HealthWeightUpdate.not_clearable, "source")

    source: health_weight_schema.Source | None = Field(default=None, description="Source of the weight data")
