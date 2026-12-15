"""The bowel movement records the server writes itself, with the provenance (``source``) a client never sets.

Every server-side writer of ``source`` takes one of these shapes; none is a request or response body.
"""

from pydantic import Field

import core.types as core_types
import modules.health.health_poop.schema as health_poop_schema


class HealthPoopImport(health_poop_schema.HealthPoopCreate):
    """Poop record written by the server itself: a profile import, or a client's record with its assigned source.

    Unlike :class:`HealthPoopCreate` it carries the provenance, which a client never sets. Every
    server-side writer of ``source`` takes ``Health<Kind>Import`` (create) or ``Health<Kind>ImportUpdate``. A record
    without a source is a manual one.

    Attributes:
        source: The source the record came from; ``manual`` when none is given.
    """

    bristol_type: health_poop_schema.StoredBristolType | None = Field(
        default=None,
        description="Bristol Stool Scale type",
    )
    source: health_poop_schema.Source = Field(
        default=health_poop_schema.Source.MANUAL, validate_default=True, description="Source of the data"
    )
    date_time: core_types.ImportedInstant = Field(..., description="Date and time of the bowel movement")
