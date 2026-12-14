"""Publish the health weight domain events through the platform publish facade."""

import uuid
from collections.abc import Iterable
from datetime import date

import jasil.publisher as platform_publisher
from sqlalchemy.orm import Session

import core.event_metadata as core_event_metadata
import modules.health.health_weight.events as health_weight_events


def publish_weight_changed(user_id: uuid.UUID, dates: Iterable[date | None], db: Session) -> None:
    """Stage ``health_weight.changed`` in the caller's transaction.

    Args:
        user_id: The records' owner.
        dates: The dates whose record was created, changed or deleted.
        db: The producer's DB session; the event is published when it commits.
    """
    payload = health_weight_events.WeightChangedPayload(
        user_id=user_id, dates=sorted({day for day in dates if day is not None})
    )
    platform_publisher.publish_on_commit(
        health_weight_events.HEALTH_WEIGHT_CHANGED,
        payload.model_dump(mode="json"),
        source="health_weight",
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        db=db,
        schema_version=payload.SCHEMA_VERSION,
    )
