"""Publish the health data source domain events through the platform publish facade."""

import uuid
from collections.abc import Callable

import jasil.publisher as platform_publisher
from sqlalchemy.orm import Session

import core.event_metadata as core_event_metadata
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.events as health_data_sources_events


def publish_priority_changed(
    user_id: uuid.UUID,
    metric: health_data_sources_constants.HealthMetric,
    db: Session,
    *,
    commit: Callable[[], None],
) -> None:
    """Publish ``health_data_sources.priority_changed``.

    Args:
        user_id: The owner of the order.
        metric: The metric the order applies to.
        db: The session to stage the event on.
        commit: Zero-arg commit callable that ends the caller's transaction.
    """
    payload = health_data_sources_events.PriorityChangedPayload(user_id=user_id, metric=metric)
    platform_publisher.publish_committing(
        health_data_sources_events.HEALTH_DATA_SOURCE_PRIORITY_CHANGED,
        payload.model_dump(mode="json"),
        source="health_data_sources",
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        db=db,
        commit=commit,
        schema_version=payload.SCHEMA_VERSION,
    )
