"""Domain event channel names owned by the Garmin Connect module."""

import uuid
from datetime import date
from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict, model_validator

import modules.garmin.constants as garmin_constants

# Published once per accepted gear, health or activity file sync when durable jobs are enabled, and again for a
# health range sync each time it is queued after a rate limit cleared; a durable subscriber runs it on a worker.
# Durable-delivery only: without durable jobs the sync runs on the module's in-process pool, so no best-effort bus
# subscriber exists for it.
GARMIN_SYNC_REQUESTED = "garmin.sync_requested"


class SyncRequestedPayload(VersionedPayload):
    """Validated payload for the ``garmin.sync_requested`` event.

    Attributes:
        user_id: The user whose Garmin Connect account to sync.
        job_id: The job the sync records its state against.
        kind: What to pull.
        start_date: First day of the range; set only for a health sync or a recent health pull. A health range
            sync's passes read the range from its sync state, and restore that state from this range when it expired.
        end_date: Last day of the range; set like ``start_date``.
        activity_id: The activity whose original file to fetch again; set only for an activity file sync.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
    job_id: uuid.UUID
    kind: garmin_constants.SyncKind
    start_date: date | None = None
    end_date: date | None = None
    activity_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _kind_needs_its_target(self) -> SyncRequestedPayload:
        """Require the date range a health sync reads and the activity an activity file sync fetches.

        Returns:
            The validated payload.

        Raises:
            ValueError: When a health sync or a recent health pull carries no start or end date, or an activity file
                sync no activity.
        """
        if self.kind in {garmin_constants.SyncKind.HEALTH, garmin_constants.SyncKind.HEALTH_RECENT} and (
            self.start_date is None or self.end_date is None
        ):
            raise ValueError("A health sync needs start_date and end_date")
        if self.kind == garmin_constants.SyncKind.ACTIVITY_FILE and self.activity_id is None:
            raise ValueError("An activity file sync needs activity_id")
        return self
