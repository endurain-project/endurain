"""Publish the health ingestion domain events through the platform publish facade."""

import jasil.publisher as platform_publisher
from sqlalchemy.orm import Session

import core.event_metadata as core_event_metadata
import modules.health.health_ingestion.events as health_ingestion_events


def publish_sync_requested(
    payload: health_ingestion_events.HealthSyncRequestedPayload, db: Session, *, source: str
) -> None:
    """Publish ``health.sync_requested`` so a durable worker runs the sync, and commit.

    The event is the work, so it is staged in the transactional outbox on ``db`` and a staging failure propagates.

    Args:
        payload: The sync.
        db: The session to stage the event on.
        source: Who asked for the sync, as recorded on the event.
    """
    platform_publisher.publish_committing(
        health_ingestion_events.HEALTH_SYNC_REQUESTED,
        payload.model_dump(mode="json"),
        source=source,
        db=db,
        commit=db.commit,
        metadata={core_event_metadata.META_USER_ID: str(payload.user_id)},
        schema_version=payload.SCHEMA_VERSION,
    )
