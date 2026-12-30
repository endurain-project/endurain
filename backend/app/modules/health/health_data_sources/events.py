"""Domain event channel names owned by the health data sources."""

import uuid
from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

import modules.health.health_data_sources.constants as health_data_sources_constants

# Published when a user saves another order of data sources for a metric, which changes the value of past days too.
HEALTH_DATA_SOURCE_PRIORITY_CHANGED = "health_data_sources.priority_changed"


class PriorityChangedPayload(VersionedPayload):
    """Validated payload for the ``health_data_sources.priority_changed`` event.

    Attributes:
        user_id: The owner of the order.
        metric: The metric the order applies to.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
    metric: health_data_sources_constants.HealthMetric
