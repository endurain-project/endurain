"""Publish the training load domain events through the platform publish facade."""

import uuid
from collections.abc import Callable

import jasil.publisher as platform_publisher
from sqlalchemy.orm import Session

import core.event_metadata as core_event_metadata
import modules.training.training_load.events as training_load_events


def publish_settings_changed(user_id: uuid.UUID, db: Session) -> None:
    """Stage ``training_load.settings_changed`` in the caller's transaction.

    Args:
        user_id: The owner of the settings.
        db: The producer's DB session; the event is published when it commits.
    """
    payload = training_load_events.SettingsChangedPayload(user_id=user_id)
    platform_publisher.publish_on_commit(
        training_load_events.TRAINING_LOAD_SETTINGS_CHANGED,
        payload.model_dump(mode="json"),
        source="training_load",
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        db=db,
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_efforts_caught_up(db: Session, *, commit: Callable[[], None]) -> None:
    """Publish ``training_load.efforts_caught_up``.

    Args:
        db: The session to stage the event on.
        commit: Zero-arg commit callable that ends the caller's transaction.
    """
    payload = training_load_events.EffortsCaughtUpPayload()
    platform_publisher.publish_committing(
        training_load_events.TRAINING_LOAD_EFFORTS_CAUGHT_UP,
        payload.model_dump(mode="json"),
        source="training_load",
        db=db,
        commit=commit,
        schema_version=payload.SCHEMA_VERSION,
    )
