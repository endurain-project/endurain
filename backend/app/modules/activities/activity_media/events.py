"""Domain events owned by the activity-media package."""

from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

#: Published when the storage of photos as WebP is switched on, and by the hourly tick while there is work, to ask for
#: a pass that converts the photos stored in another format. A durable subscriber runs it on an enrichment worker;
#: without durable jobs the bus subscriber runs it on the in-process enrichment pool.
WEBP_CONVERSION_REQUESTED = "activity_media.webp_conversion_requested"


class WebpConversionRequestedPayload(VersionedPayload):
    """Validated payload for a request to convert photos, which names none: the pass finds what is due."""

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1
