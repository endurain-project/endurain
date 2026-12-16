"""Publish the users domain events through the platform publish facade."""

import uuid
from collections.abc import Callable

import jasil.publisher as platform_publisher
from sqlalchemy.orm import Session

import core.event_metadata as core_event_metadata
import modules.users.users.events as users_events


def publish_deletion_requested(
    user_id: uuid.UUID, job_id: uuid.UUID, db: Session, *, commit: Callable[[], None], source: str
) -> None:
    """Publish ``users.deletion_requested`` so a durable worker erases the account.

    The event is the work, so it is staged in the transactional outbox on ``db`` and a staging
    failure propagates.

    Args:
        user_id: The user whose account to erase.
        job_id: The job the erasure records its state against.
        db: The session to stage the event on.
        commit: Zero-arg commit callable that ends the caller's transaction.
        source: Who asked for the deletion, as recorded on the event.
    """
    payload = users_events.DeletionRequestedPayload(user_id=user_id, job_id=job_id)
    platform_publisher.publish_committing(
        users_events.USERS_DELETION_REQUESTED,
        payload.model_dump(mode="json"),
        source=source,
        db=db,
        commit=commit,
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_admin_promoted(user_id: uuid.UUID, admin_user_id: uuid.UUID, db: Session) -> None:
    """Stage ``users.admin_promoted`` for one administrator in the caller's transaction.

    Args:
        user_id: The user who was given administrator access.
        admin_user_id: The administrator who is told.
        db: The producer's DB session; the event is published when it commits.
    """
    payload = users_events.AdminPromotedPayload(user_id=user_id, admin_user_id=admin_user_id)
    platform_publisher.publish_on_commit(
        users_events.USERS_ADMIN_PROMOTED,
        payload.model_dump(mode="json"),
        source="api:users",
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        db=db,
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_body_profile_changed(user_id: uuid.UUID, db: Session) -> None:
    """Stage ``users.body_profile_changed`` in the caller's transaction.

    Args:
        user_id: The user whose birthdate or gender changed.
        db: The producer's DB session; the event is published when it commits.
    """
    payload = users_events.BodyProfileChangedPayload(user_id=user_id)
    platform_publisher.publish_on_commit(
        users_events.USERS_BODY_PROFILE_CHANGED,
        payload.model_dump(mode="json"),
        source="api:users",
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        db=db,
        schema_version=payload.SCHEMA_VERSION,
    )
