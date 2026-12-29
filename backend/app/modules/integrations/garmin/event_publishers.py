"""Publish the Garmin Connect domain events through the platform publish facade."""

import uuid
from collections.abc import Callable

import jasil.publisher as platform_publisher
from sqlalchemy.orm import Session

import core.event_metadata as core_event_metadata
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.events as garmin_events


def publish_sync_requested(
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    kind: garmin_constants.SyncKind,
    db: Session,
    *,
    commit: Callable[[], None],
    activity_id: uuid.UUID | None = None,
) -> None:
    """Publish ``garmin.sync_requested`` so a durable worker runs the sync.

    The event is the work, so it is staged in the transactional outbox on ``db`` and a
    staging failure propagates.

    Args:
        user_id: The user whose account to sync.
        job_id: The job the sync records its state against.
        kind: What to pull.
        db: The session to stage the event on.
        commit: Zero-arg commit callable that ends the caller's transaction.
        activity_id: The activity whose original file to fetch again, for an activity file sync.
    """
    payload = garmin_events.SyncRequestedPayload(user_id=user_id, job_id=job_id, kind=kind, activity_id=activity_id)
    platform_publisher.publish_committing(
        garmin_events.GARMIN_SYNC_REQUESTED,
        payload.model_dump(mode="json"),
        source=garmin_constants.SYNC_SOURCE_API,
        db=db,
        commit=commit,
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        schema_version=payload.SCHEMA_VERSION,
    )
