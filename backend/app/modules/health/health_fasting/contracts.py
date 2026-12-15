"""The fasting sessions the server writes itself, with the provenance (``source``) a client never sets.

Every server-side writer of ``source`` takes one of these shapes; none is a request or response body.
"""

from pydantic import Field

import core.types as core_types
import modules.health.health_fasting.schema as health_fasting_schema


class HealthFastingImport(health_fasting_schema.HealthFastingCreate):
    """Fasting session written by the server itself: a profile import, or a client's session with its source.

    Unlike :class:`HealthFastingCreate` it carries the provenance, which a client never sets. Every
    server-side writer of ``source`` takes ``Health<Kind>Import`` (create) or ``Health<Kind>ImportUpdate``. A
    session without a source is a manual one.

    Attributes:
        source: The source the session came from; ``manual`` when none is given.
    """

    source: health_fasting_schema.Source = Field(
        default=health_fasting_schema.Source.MANUAL, validate_default=True, description="Data source for the record"
    )
    fast_start_time: core_types.ImportedInstant = Field(..., description="Start time of fast")
    fast_end_time: core_types.ImportedInstant | None = Field(default=None, description="End time of fast")
