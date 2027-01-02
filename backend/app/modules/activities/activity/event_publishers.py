"""Publish the activities domain events through the platform publish facade.

Thin domain layer co-locating the module's event publishers: each function knows
its channel and correlation metadata and delegates envelope assembly, ambient
request-id stamping, best-effort delivery, and the durable outbox to
:mod:`jasil.publisher`. Producers (``store_activity``, the edit/bulk-edit
service, the delete route) call these instead of building events themselves, so
they stay ignorant of the substrate and of who subscribes. They only stage: the
caller commits, and the event follows that commit. When durable jobs are enabled
the outbox row joins the caller's transaction, so it commits or rolls back with
the domain rows; otherwise the event dispatches on the bus after the outermost
commit and is dropped on rollback.
"""

import uuid
from collections.abc import Callable, Iterable, Sequence

import jasil.publisher as platform_publisher
from sqlalchemy.orm import Session

import core.event_metadata as core_event_metadata
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.events as activity_events


def publish_activity_created(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session,
    *,
    source: str,
    parent_activity_id: uuid.UUID | None = None,
    channel: str | None = None,
) -> None:
    """Publish ``activity.created`` for a freshly stored activity.

    Args:
        activity_id: The stored activity's ID.
        user_id: The owning user's ID. Carried in the **payload** (a subscriber
            such as thumbnail generation needs the owner to load the activity's
            own streams) and mirrored into the **metadata** for event-log
            correlation.
        db: The producer's DB session, used for durable outbox delivery when
            durable jobs are enabled.
        source: Where the activity came from (e.g. ``ingest:upload``), for event-log
            correlation.
        parent_activity_id: The multisport activity the stored activity is a leg
            of, so a subscriber can tell a leg from the activity the athlete sees.
        channel: How the activity arrived, so a subscriber can tell a bulk import from an upload; ``None`` when not
            known.
    """
    payload = activity_events.ActivityCreatedPayload(
        activity_id=activity_id,
        user_id=user_id,
        parent_activity_id=parent_activity_id,
        channel=channel,
    )
    metadata = {
        core_event_metadata.META_ACTIVITY_ID: str(activity_id),
        core_event_metadata.META_USER_ID: str(user_id),
    }
    platform_publisher.publish_on_commit(
        activity_events.ACTIVITY_CREATED,
        payload.model_dump(mode="json"),
        source=source,
        metadata=metadata,
        db=db,
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_activity_updated(
    activity_id: uuid.UUID,
    user_id: uuid.UUID | None,
    db: Session,
    *,
    changed_fields: Iterable[str],
    source: str,
) -> None:
    """Publish ``activity.updated`` after an activity's own columns changed.

    Args:
        activity_id: The updated activity's ID.
        user_id: The owning user's ID, carried in the payload (a subscriber needs
            the owner to re-read the activity) and mirrored into the metadata for
            event-log correlation.
        changed_fields: The columns this update wrote. Sorted before publishing so
            an event-log reader (and a test) sees a stable order regardless of the
            producer's iteration order.
        source: Origin label identifying the operation, for event-log correlation.
        db: The producer's DB session, used for durable outbox delivery when
            durable jobs are enabled.
    """
    payload = activity_events.ActivityUpdatedPayload(
        activity_id=activity_id,
        user_id=user_id,
        changed_fields=sorted(changed_fields),
    )
    metadata = {
        core_event_metadata.META_ACTIVITY_ID: str(activity_id),
        core_event_metadata.META_USER_ID: str(user_id),
    }
    platform_publisher.publish_on_commit(
        activity_events.ACTIVITY_UPDATED,
        payload.model_dump(mode="json"),
        source=source,
        metadata=metadata,
        db=db,
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_activity_sport_changed(
    activity_id: uuid.UUID,
    user_id: uuid.UUID | None,
    parent_activity_id: uuid.UUID | None,
    db: Session,
    *,
    source: str,
) -> None:
    """Publish ``activity.sport_changed`` after an edit changed an activity's sport.

    Args:
        activity_id: The activity whose sport changed.
        user_id: The owning user's ID, carried in the payload and mirrored into the metadata for event-log
            correlation.
        parent_activity_id: The multisport activity it is a leg of, or ``None``.
        db: The producer's DB session, used for durable outbox delivery when durable jobs are enabled.
        source: Origin label identifying the operation, for event-log correlation.
    """
    payload = activity_events.ActivitySportChangedPayload(
        activity_id=activity_id,
        user_id=user_id,
        parent_activity_id=parent_activity_id,
    )
    metadata = {
        core_event_metadata.META_ACTIVITY_ID: str(activity_id),
        core_event_metadata.META_USER_ID: str(user_id),
    }
    platform_publisher.publish_on_commit(
        activity_events.ACTIVITY_SPORT_CHANGED,
        payload.model_dump(mode="json"),
        source=source,
        metadata=metadata,
        db=db,
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_activity_hidden_changed(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session,
    *,
    source: str,
) -> None:
    """Publish ``activity.hidden_changed`` after an edit hid an activity from everyone or showed it again.

    Args:
        activity_id: The activity that was hidden or shown.
        user_id: The owning user's ID, carried in the payload and mirrored into the metadata for event-log
            correlation.
        db: The producer's DB session, used for durable outbox delivery when durable jobs are enabled.
        source: Origin label identifying the operation, for event-log correlation.
    """
    payload = activity_events.ActivityHiddenChangedPayload(activity_id=activity_id, user_id=user_id)
    metadata = {
        core_event_metadata.META_ACTIVITY_ID: str(activity_id),
        core_event_metadata.META_USER_ID: str(user_id),
    }
    platform_publisher.publish_on_commit(
        activity_events.ACTIVITY_HIDDEN_CHANGED,
        payload.model_dump(mode="json"),
        source=source,
        metadata=metadata,
        db=db,
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_activity_threshold_use_changed(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session,
    *,
    source: str,
) -> None:
    """Publish ``activity.threshold_use_changed`` after an edit left an activity out of the detected thresholds or back.

    Args:
        activity_id: The activity that was left out or counts again.
        user_id: The owning user's ID, carried in the payload and mirrored into the metadata for event-log
            correlation.
        db: The producer's DB session, used for durable outbox delivery when durable jobs are enabled.
        source: Origin label identifying the operation, for event-log correlation.
    """
    payload = activity_events.ActivityThresholdUseChangedPayload(activity_id=activity_id, user_id=user_id)
    metadata = {
        core_event_metadata.META_ACTIVITY_ID: str(activity_id),
        core_event_metadata.META_USER_ID: str(user_id),
    }
    platform_publisher.publish_on_commit(
        activity_events.ACTIVITY_THRESHOLD_USE_CHANGED,
        payload.model_dump(mode="json"),
        source=source,
        metadata=metadata,
        db=db,
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_activity_race_changed(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session,
    *,
    source: str,
) -> None:
    """Publish ``activity.race_changed`` after an edit, or becoming a leg, changed whether an activity was a race.

    Args:
        activity_id: The activity whose answer changed.
        user_id: The owning user's ID, carried in the payload and mirrored into the metadata for event-log
            correlation.
        db: The producer's DB session, used for durable outbox delivery when durable jobs are enabled.
        source: Origin label identifying the operation, for event-log correlation.
    """
    payload = activity_events.ActivityRaceChangedPayload(activity_id=activity_id, user_id=user_id)
    metadata = {
        core_event_metadata.META_ACTIVITY_ID: str(activity_id),
        core_event_metadata.META_USER_ID: str(user_id),
    }
    platform_publisher.publish_on_commit(
        activity_events.ACTIVITY_RACE_CHANGED,
        payload.model_dump(mode="json"),
        source=source,
        metadata=metadata,
        db=db,
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_activities_updated(
    activity_ids: Sequence[uuid.UUID],
    user_id: uuid.UUID | None,
    db: Session,
    *,
    changed_fields: Iterable[str],
    source: str,
) -> None:
    """Publish one ``activity.updated`` per activity touched by a bulk update.

    One event per row rather than a single "many activities changed" event: a
    subscriber's unit of work is one activity, so a batched fact would force
    every consumer to re-derive the id list the producer already has — the same
    reasoning as :func:`publish_activities_deleted`.

    The whole batch is staged in the caller's transaction and published with
    :func:`jasil.publisher.publish_many_on_commit`, so the updates and their
    events commit together.

    Args:
        activity_ids: IDs of the updated activities. May be empty, in which case
            nothing is published.
        user_id: The owning user's ID, attached as correlation metadata.
        changed_fields: The columns the bulk update wrote (identical for every
            row in the batch, which is what makes one field list correct here).
        db: The producer's DB session holding the staged updates.
        source: Origin label identifying the operation.
    """
    fields = sorted(changed_fields)
    platform_publisher.publish_many_on_commit(
        activity_events.ACTIVITY_UPDATED,
        [
            activity_events.ActivityUpdatedPayload(
                activity_id=activity_id, user_id=user_id, changed_fields=fields
            ).model_dump(mode="json")
            for activity_id in activity_ids
        ],
        source=source,
        metadata_for=lambda payload: {
            core_event_metadata.META_ACTIVITY_ID: payload["activity_id"],
            core_event_metadata.META_USER_ID: str(user_id),
        },
        db=db,
        schema_version=activity_events.ActivityUpdatedPayload.SCHEMA_VERSION,
    )


def publish_activities_deleted(
    deleted: Sequence[activity_contracts.DeletedActivity],
    user_id: uuid.UUID | None,
    db: Session,
    *,
    source: str,
) -> None:
    """Publish one ``activity.deleted`` per activity a delete removed, a multisport activity's legs included.

    Every delete (the route, unlinking Strava, deleting a user account) publishes the same fact: the cleanup
    subscribers key a blob off the deleted activity's id and file row, and no row remains to find them from
    afterwards. Their sweeps are the net for a dropped event, but the event is what reclaims the blobs promptly.

    The whole batch is staged in the caller's transaction and published with
    :func:`jasil.publisher.publish_many_on_commit`, so the deletes and their
    events commit together.

    Args:
        deleted: The removed activities. May be empty, in which case nothing is published.
        user_id: The owning user's ID, carried in each payload and attached as correlation metadata.
        db: The producer's DB session holding the staged deletes.
        source: Origin label identifying the bulk operation.
    """
    platform_publisher.publish_many_on_commit(
        activity_events.ACTIVITY_DELETED,
        [
            activity_events.ActivityDeletedPayload(
                activity_id=item.id, file_id=item.file_id, user_id=user_id
            ).model_dump(mode="json")
            for item in deleted
        ],
        source=source,
        metadata_for=lambda payload: {
            core_event_metadata.META_ACTIVITY_ID: payload["activity_id"],
            core_event_metadata.META_USER_ID: str(user_id),
        },
        db=db,
        schema_version=activity_events.ActivityDeletedPayload.SCHEMA_VERSION,
    )


def publish_visibility_edit_requested(
    user_id: uuid.UUID, job_id: uuid.UUID, visibility: int, db: Session, *, commit: Callable[[], None]
) -> None:
    """Publish ``activities.visibility_edit_requested`` so a durable worker applies the edit.

    The event is the work, so it is staged in the transactional outbox on ``db`` and a staging failure
    propagates.

    Args:
        user_id: The user whose activities to edit.
        job_id: The job the edit records its state against.
        visibility: The visibility to apply.
        db: The session to stage the event on.
        commit: Zero-arg commit callable that ends the caller's transaction.
    """
    payload = activity_events.VisibilityEditRequestedPayload(user_id=user_id, job_id=job_id, visibility=visibility)
    platform_publisher.publish_committing(
        activity_events.ACTIVITIES_VISIBILITY_EDIT_REQUESTED,
        payload.model_dump(mode="json"),
        source="api:bulk_edit_activities",
        db=db,
        commit=commit,
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        schema_version=payload.SCHEMA_VERSION,
    )
