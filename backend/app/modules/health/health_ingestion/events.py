"""Domain event channel names owned by the health ingestion module."""

import uuid
from datetime import date
from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

# Published once per accepted health sync when durable jobs are enabled, and again for a range sync each time it is
# queued after a rate limit cleared; a durable subscriber runs it on a worker. Durable-delivery only: without durable
# jobs the sync runs on the module's in-process pool, so no best-effort bus subscriber exists for it.
HEALTH_SYNC_REQUESTED = "health.sync_requested"


class HealthSyncRequestedPayload(VersionedPayload):
    """Validated payload for the ``health.sync_requested`` event.

    Attributes:
        user_id: The user whose account to sync.
        job_id: The job the sync records its state against.
        provider: The provider to sync from.
        recent: Whether this is the scheduled pull of the recent days, not a range.
        start_date: First day to fetch.
        end_date: Last day to fetch, inclusive.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
    job_id: uuid.UUID
    provider: str
    recent: bool = False
    start_date: date
    end_date: date
