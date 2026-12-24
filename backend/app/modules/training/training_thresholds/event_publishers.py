"""Publish the training thresholds domain events through the platform publish facade."""

import uuid

import jasil.publisher as platform_publisher
from sqlalchemy.orm import Session

import core.event_metadata as core_event_metadata
import modules.training.training_thresholds.events as training_thresholds_events


def publish_entered_changed(user_id: uuid.UUID, db: Session) -> None:
    """Stage ``training_thresholds.entered_changed`` in the caller's transaction.

    Args:
        user_id: The owner of the entered values.
        db: The producer's DB session; the event is published when it commits.
    """
    payload = training_thresholds_events.EnteredThresholdsChangedPayload(user_id=user_id)
    platform_publisher.publish_on_commit(
        training_thresholds_events.TRAINING_THRESHOLDS_ENTERED_CHANGED,
        payload.model_dump(mode="json"),
        source="training_thresholds",
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        db=db,
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_detected_changed(user_id: uuid.UUID, db: Session) -> None:
    """Stage ``training_thresholds.detected_changed`` in the caller's transaction.

    Args:
        user_id: The owner of the detected values.
        db: The producer's DB session; the event is published when it commits.
    """
    payload = training_thresholds_events.DetectedThresholdsChangedPayload(user_id=user_id)
    platform_publisher.publish_on_commit(
        training_thresholds_events.TRAINING_THRESHOLDS_DETECTED_CHANGED,
        payload.model_dump(mode="json"),
        source="training_thresholds",
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        db=db,
        schema_version=payload.SCHEMA_VERSION,
    )
