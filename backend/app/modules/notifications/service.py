"""Application logic for notifications.

The user-facing reads and the mark-as-read writes behind the router, and the
creation of notifications in reaction to activity and follower events. Every
write commits here; the live websocket push is the caller's concern, so these
are safe to run on a durable-job worker thread where there is no event loop.

What other modules may consume lives in :mod:`modules.notifications.integration_service`.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

import core.database as core_database
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import modules.activities.activity_best_efforts.integration_service as activity_best_efforts_integration
import modules.auth.identity_providers.integration_service as idp_integration
import modules.notifications.constants as notifications_constants
import modules.notifications.crud as notifications_crud
import modules.notifications.schema as notifications_schema
import modules.server_settings.integration_service as server_settings_integration
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema

logger = core_logger.get_logger(__name__)


def user_reference_options(user: users_schema.UserRead) -> dict[str, object]:
    """Build the notification options that name another user.

    Args:
        user: The user the notification refers to.

    Returns:
        The options carrying the user's ID, name and username.
    """
    return {"user_id": str(user.id), "user_name": user.name, "user_username": user.username}


def count_unread_notifications(user_id: uuid.UUID, db: Session) -> int:
    """Count the user's unread notifications.

    Args:
        user_id: The owning user.
        db: Database session.

    Returns:
        Number of unread notifications for the user.
    """
    return notifications_crud.count_user_unread_notifications(user_id, db)


def get_notification(
    notification_id: uuid.UUID, user_id: uuid.UUID, db: Session
) -> notifications_schema.NotificationRead:
    """Return one of the user's notifications.

    Args:
        notification_id: The notification to fetch.
        user_id: The owning user.
        db: Database session.

    Returns:
        The notification.

    Raises:
        NotFoundError: When the user has no such notification.
    """
    notification = notifications_crud.get_user_notification_by_id(notification_id, user_id, db)
    if notification is None:
        raise core_exceptions.NotFoundError("Notification not found")
    return notification


def list_notifications(
    user_id: uuid.UUID,
    db: Session,
    *,
    cursor: str | None,
    num_records: int,
    unread_only: bool = False,
) -> notifications_schema.NotificationPage:
    """Return one keyset slice of the user's notifications, newest first.

    Args:
        user_id: The owning user.
        db: Database session.
        cursor: Opaque cursor from the previous slice, or ``None`` to start.
        num_records: Slice size.
        unread_only: Keep only the notifications that have not been read.

    Returns:
        The slice and the cursor for the next one.

    Raises:
        InvalidInputError: When the cursor is not one this server issued.
    """
    after = core_pagination.decode_uuid_cursor(cursor) if cursor else None
    # Over-fetch by one: the extra row proves another slice exists without a second query.
    rows = notifications_crud.get_user_notifications_after(user_id, after, num_records + 1, db, unread_only=unread_only)
    items = rows[:num_records]
    next_cursor = core_pagination.encode_cursor(items[-1].created_at, items[-1].id) if len(rows) > num_records else None
    return notifications_schema.NotificationPage(items=items, num_records=num_records, next_cursor=next_cursor)


def mark_notification_as_read(notification_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> None:
    """Mark one of the user's notifications as read.

    Args:
        notification_id: The notification to mark.
        user_id: The owning user.
        db: Database session.

    Raises:
        NotFoundError: When the user has no such notification.
    """
    if notifications_crud.mark_notification_as_read(notification_id, user_id, db) is None:
        raise core_exceptions.NotFoundError("Notification not found")
    db.commit()
    logger.info(
        "Marked notification as read",
        extra=core_logger.context(notification_id=str(notification_id), user_id=user_id),
    )


def mark_notifications_as_read(notification_ids: list[uuid.UUID], user_id: uuid.UUID, db: Session) -> None:
    """Mark some of the user's notifications as read; ids that are not the user's are skipped.

    Args:
        notification_ids: The notifications to mark.
        user_id: The owning user.
        db: Database session.
    """
    notifications_crud.mark_notifications_as_read(notification_ids, user_id, db)
    db.commit()
    logger.info("Marked notifications as read", extra=core_logger.context(user_id=user_id, count=len(notification_ids)))


def delete_notification(notification_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> None:
    """Delete one of the user's notifications.

    Args:
        notification_id: The notification to delete.
        user_id: The owning user.
        db: Database session.

    Raises:
        NotFoundError: When the user has no such notification.
    """
    if not notifications_crud.delete_user_notification(notification_id, user_id, db):
        raise core_exceptions.NotFoundError("Notification not found")
    db.commit()
    logger.info(
        "Deleted notification", extra=core_logger.context(notification_id=str(notification_id), user_id=user_id)
    )


def mark_all_notifications_as_read(user_id: uuid.UUID, db: Session) -> None:
    """Mark every unread notification of the user as read.

    Args:
        user_id: The owning user.
        db: Database session.
    """
    notifications_crud.mark_all_notifications_as_read(user_id, db)
    db.commit()
    logger.info("Marked all notifications as read", extra=core_logger.context(user_id=user_id))


def delete_read_notifications(db: Session) -> int:
    """Delete read notifications past the retention period, one batch per commit.

    Args:
        db: Database session.

    Returns:
        Number of notifications deleted; zero when the retention setting disables pruning.
    """
    retention_days = server_settings_integration.get_read_notification_retention_days(db)
    if retention_days <= 0:
        return 0
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    total = core_database.delete_in_batches(
        lambda limit: notifications_crud.delete_read_notifications_before(cutoff, limit, db), db
    )
    logger.info("Purged read notifications", extra=core_logger.context(deleted=total))
    return total


def _record_event_notification(
    user_id: uuid.UUID,
    notification_type: notifications_constants.NotificationType,
    ws_message: str,
    options: dict[str, object],
    source_event_id: str,
    db: Session,
) -> tuple[notifications_schema.NotificationRead, str, bool]:
    """Record an event-driven notification once and commit it.

    Delivery is at-least-once, so the row is keyed by the source event: a
    redelivered event finds its notification instead of creating a second one.

    Args:
        user_id: The user who owns the notification.
        notification_type: The notification type to record.
        ws_message: The websocket message type the caller should push.
        options: The notification options.
        source_event_id: Stable durable event identifier.
        db: Database session.

    Returns:
        The notification, the websocket message type the caller should push, and
        whether this call created it (False for a redelivered event).
    """
    notification, created = notifications_crud.create_notification_once(
        notifications_schema.NotificationCreate(
            user_id=user_id,
            type=notification_type,
            source_event_id=source_event_id,
            options=options,
        ),
        db,
    )
    db.commit()
    logger.debug(
        "Recorded notification",
        extra=core_logger.context(
            user_id=user_id, notification_id=str(notification.id), notification_type=notification_type, created=created
        ),
    )
    return notification, ws_message, created


def create_activity_created_notification(
    user_id: uuid.UUID,
    activity_id: uuid.UUID,
    source_event_id: str,
    db: Session,
) -> tuple[notifications_schema.NotificationRead, str, bool]:
    """Record the notification for a newly stored activity.

    Args:
        user_id: The owner to notify.
        activity_id: The stored activity.
        source_event_id: Stable durable event identifier.
        db: Database session.

    Returns:
        The notification, the websocket message type the caller should push, and
        whether this call created it (False for a redelivered event).
    """
    notification_type = notifications_constants.NotificationType.NEW_ACTIVITY
    ws_message = notifications_constants.NEW_ACTIVITY_WS_MESSAGE
    return _record_event_notification(
        user_id, notification_type, ws_message, {"activity_id": str(activity_id)}, source_event_id, db
    )


def create_personal_record_notification(
    user_id: uuid.UUID,
    activity_id: uuid.UUID,
    source_event_id: str,
    db: Session,
) -> tuple[notifications_schema.NotificationRead, str, bool] | None:
    """Record the notification that a new activity beat personal records, one for all of them.

    Args:
        user_id: The owner to notify.
        activity_id: The new activity.
        source_event_id: Stable durable event identifier.
        db: Database session.

    Returns:
        The notification, the websocket message type the caller should push, and whether this call created it, or
        None when the activity beat no record or no longer exists.
    """
    beaten = activity_best_efforts_integration.list_newly_beaten_records(activity_id, db)
    if not beaten:
        return None
    options = notifications_schema.PersonalRecordNotificationOptions(
        activity_id=activity_id, record_type=beaten[0], record_count=len(beaten)
    )
    return _record_event_notification(
        user_id,
        notifications_constants.NotificationType.PERSONAL_RECORD,
        notifications_constants.PERSONAL_RECORD_WS_MESSAGE,
        options.model_dump(mode="json"),
        source_event_id,
        db,
    )


def create_provider_sync_finished_notification(
    user_id: uuid.UUID,
    options: notifications_schema.ProviderSyncFinishedNotificationOptions,
    source_event_id: str,
    db: Session,
) -> tuple[notifications_schema.NotificationRead, str, bool]:
    """Record the notification that a date-range sync of a provider ended.

    Args:
        user_id: The user whose sync ended, who owns the notification row.
        options: What the notification says: the provider, the data, the range and the outcome.
        source_event_id: Stable durable event identifier.
        db: Database session.

    Returns:
        The notification, the websocket message type the caller should push, and
        whether this call created it (False for a redelivered event).

    Raises:
        NotFoundError: When the user no longer exists.
    """
    return _record_event_notification(
        user_id,
        notifications_constants.NotificationType.PROVIDER_SYNC_FINISHED,
        notifications_constants.PROVIDER_SYNC_FINISHED_WS_MESSAGE,
        options.model_dump(mode="json"),
        source_event_id,
        db,
    )


def create_bulk_import_finished_notification(
    user_id: uuid.UUID,
    options: notifications_schema.BulkImportFinishedNotificationOptions,
    source_event_id: str,
    db: Session,
) -> tuple[notifications_schema.NotificationRead, str, bool]:
    """Record the notification that a bulk import ended.

    Args:
        user_id: The user whose import ended, who owns the notification row.
        options: What the notification says: the format, the outcome and what happened to the files.
        source_event_id: Stable durable event identifier.
        db: Database session.

    Returns:
        The notification, the websocket message type the caller should push, and
        whether this call created it (False for a redelivered event).

    Raises:
        NotFoundError: When the user no longer exists.
    """
    return _record_event_notification(
        user_id,
        notifications_constants.NotificationType.BULK_IMPORT_FINISHED,
        notifications_constants.BULK_IMPORT_FINISHED_WS_MESSAGE,
        options.model_dump(mode="json"),
        source_event_id,
        db,
    )


def _create_user_reference_notification(
    named_user_id: uuid.UUID,
    owner_user_id: uuid.UUID,
    notification_type: notifications_constants.NotificationType,
    ws_message: str,
    source_event_id: str,
    db: Session,
) -> tuple[notifications_schema.NotificationRead, str, bool]:
    """Record a notification that names another user.

    Args:
        named_user_id: The user the notification refers to.
        owner_user_id: The user who owns the notification row.
        notification_type: The notification type to record.
        ws_message: The websocket message type the caller should push.
        source_event_id: Stable durable event identifier.
        db: Database session.

    Returns:
        The notification, the websocket message type to push, and whether this call created it.

    Raises:
        NotFoundError: When the named user no longer exists.
    """
    user = users_integration.get_user(named_user_id, db)
    if user is None:
        raise core_exceptions.NotFoundError("User not found")
    return _record_event_notification(
        owner_user_id, notification_type, ws_message, user_reference_options(user), source_event_id, db
    )


def create_activity_interaction_notification(
    notification_type: notifications_constants.NotificationType,
    actor_id: uuid.UUID,
    owner_id: uuid.UUID,
    activity_id: uuid.UUID,
    source_event_id: str,
    db: Session,
) -> tuple[notifications_schema.NotificationRead, str, bool] | None:
    """Record the notification that someone liked or commented on an activity.

    Notifications are coalesced: while the owner has an unread notification of this type from the same actor about the
    same activity, nothing is created. The owner's lock is taken before the check and held to the commit, so two
    events delivered at once create one notification.

    Args:
        notification_type: ``ACTIVITY_LIKE`` or ``ACTIVITY_COMMENT``.
        actor_id: The user who liked or commented, named in the notification.
        owner_id: The activity's owner, who owns the notification row.
        activity_id: The activity the interaction is on.
        source_event_id: Stable durable event identifier.
        db: Database session.

    Returns:
        The notification, the websocket message type the caller should push, and whether this call created it, or
        None when an unread notification already covers the interaction.

    Raises:
        NotFoundError: When the actor no longer exists.
    """
    notifications_crud.lock_interaction_notifications(owner_id, db)
    if notifications_crud.has_unread_interaction_notification(owner_id, notification_type, actor_id, activity_id, db):
        return None
    ws_message = (
        notifications_constants.ACTIVITY_LIKE_WS_MESSAGE
        if notification_type is notifications_constants.NotificationType.ACTIVITY_LIKE
        else notifications_constants.ACTIVITY_COMMENT_WS_MESSAGE
    )
    user = users_integration.get_user(actor_id, db)
    if user is None:
        raise core_exceptions.NotFoundError("User not found")
    options = {**user_reference_options(user), "activity_id": str(activity_id)}
    return _record_event_notification(owner_id, notification_type, ws_message, options, source_event_id, db)


def create_follow_request_notification(
    requester_user_id: uuid.UUID,
    target_user_id: uuid.UUID,
    source_event_id: str,
    db: Session,
) -> tuple[notifications_schema.NotificationRead, str, bool]:
    """Record the notification for a new follow request.

    Args:
        requester_user_id: The user who asked to follow, named in the notification.
        target_user_id: The user to notify, who owns the notification row.
        source_event_id: Stable durable event identifier.
        db: Database session.

    Returns:
        The notification, the websocket message type the caller should push, and
        whether this call created it.

    Raises:
        NotFoundError: When the requesting user no longer exists.
    """
    return _create_user_reference_notification(
        requester_user_id,
        target_user_id,
        notifications_constants.NotificationType.NEW_FOLLOWER_REQUEST,
        notifications_constants.NEW_FOLLOWER_REQUEST_WS_MESSAGE,
        source_event_id,
        db,
    )


def create_follow_accepted_notification(
    accepter_user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    source_event_id: str,
    db: Session,
) -> tuple[notifications_schema.NotificationRead, str, bool]:
    """Record the notification for an accepted follow request.

    Args:
        accepter_user_id: The user who accepted, named in the notification.
        requester_user_id: The original requester to notify, who owns the row.
        source_event_id: Stable durable event identifier.
        db: Database session.

    Returns:
        The notification, the websocket message type the caller should push, and
        whether this call created it.

    Raises:
        NotFoundError: When the accepting user no longer exists.
    """
    return _create_user_reference_notification(
        accepter_user_id,
        requester_user_id,
        notifications_constants.NotificationType.NEW_FOLLOWER_REQUEST_ACCEPTED,
        notifications_constants.NEW_FOLLOWER_REQUEST_ACCEPTED_WS_MESSAGE,
        source_event_id,
        db,
    )


def create_admin_sign_up_approval_notification(
    user_id: uuid.UUID,
    admin_user_id: uuid.UUID,
    source_event_id: str,
    db: Session,
) -> tuple[notifications_schema.NotificationRead, str, bool]:
    """Record the notification asking an admin to approve a sign-up.

    Args:
        user_id: The user who signed up, named in the notification.
        admin_user_id: The admin to notify, who owns the notification row.
        source_event_id: Stable durable event identifier.
        db: Database session.

    Returns:
        The notification, the websocket message type the caller should push, and
        whether this call created it.

    Raises:
        NotFoundError: When the user who signed up no longer exists.
    """
    return _create_user_reference_notification(
        user_id,
        admin_user_id,
        notifications_constants.NotificationType.ADMIN_NEW_SIGN_UP_APPROVAL_REQUEST,
        notifications_constants.ADMIN_NEW_SIGN_UP_APPROVAL_REQUEST_WS_MESSAGE,
        source_event_id,
        db,
    )


def create_admin_user_promoted_notification(
    user_id: uuid.UUID,
    admin_user_id: uuid.UUID,
    source_event_id: str,
    db: Session,
) -> tuple[notifications_schema.NotificationRead, str, bool]:
    """Record the notification telling an admin that a user was given administrator access.

    Args:
        user_id: The user who was promoted, named in the notification.
        admin_user_id: The admin to notify, who owns the notification row.
        source_event_id: Stable durable event identifier.
        db: Database session.

    Returns:
        The notification, the websocket message type the caller should push, and
        whether this call created it.

    Raises:
        NotFoundError: When the promoted user no longer exists.
    """
    return _create_user_reference_notification(
        user_id,
        admin_user_id,
        notifications_constants.NotificationType.ADMIN_USER_PROMOTED,
        notifications_constants.ADMIN_USER_PROMOTED_WS_MESSAGE,
        source_event_id,
        db,
    )


def remove_follow_request_notifications(requester_user_id: uuid.UUID, target_user_id: uuid.UUID, db: Session) -> bool:
    """Delete the "wants to follow you" notifications a removed follow request left behind.

    Args:
        requester_user_id: The user whose request was removed, named in the notifications.
        target_user_id: The user who owns the notifications.
        db: Database session.

    Returns:
        True when at least one notification was deleted.
    """
    deleted = notifications_crud.delete_user_reference_notifications(
        target_user_id,
        notifications_constants.NotificationType.NEW_FOLLOWER_REQUEST,
        requester_user_id,
        db,
    )
    db.commit()
    logger.debug(
        "Removed follow-request notifications",
        extra=core_logger.context(requester_user_id=requester_user_id, target_user_id=target_user_id, deleted=deleted),
    )
    return deleted > 0


def create_idp_linked_notification(
    user_id: uuid.UUID,
    idp_id: uuid.UUID,
    source_event_id: str,
    db: Session,
) -> tuple[notifications_schema.NotificationRead, str, bool]:
    """Record the notification that a sign-in provider was linked to the account.

    The provider's name is included when it still exists; a provider deleted since
    the event leaves the notification without one.

    Args:
        user_id: The user whose account gained the link, who owns the notification row.
        idp_id: The linked identity provider.
        source_event_id: Stable durable event identifier.
        db: Database session.

    Returns:
        The notification, the websocket message type the caller should push, and
        whether this call created it.

    Raises:
        NotFoundError: When the user no longer exists.
    """
    if users_integration.get_user(user_id, db) is None:
        raise core_exceptions.NotFoundError("User not found")
    idp = idp_integration.get_identity_provider(idp_id, db)
    return _record_event_notification(
        user_id,
        notifications_constants.NotificationType.IDP_LINKED,
        notifications_constants.IDP_LINKED_WS_MESSAGE,
        {"idp_id": str(idp_id), "idp_name": idp.name if idp is not None else None},
        source_event_id,
        db,
    )


def create_account_security_changed_notification(
    user_id: uuid.UUID,
    change: str,
    idp_id: uuid.UUID | None,
    source_event_id: str,
    db: Session,
    *,
    access_type: str | None = None,
    backup_codes_remaining: int | None = None,
    identity_links_removed: bool = False,
) -> tuple[notifications_schema.NotificationRead, str, bool]:
    """Record the notification that a security setting of the account changed.

    For an identity-provider change the provider's name is included when it still exists; a provider deleted
    since the event leaves the notification without one.

    Args:
        user_id: The user whose account security changed, who owns the notification row.
        change: The kind of change, an ``AccountSecurityChange`` value.
        idp_id: The identity provider concerned, for an unlink.
        source_event_id: Stable durable event identifier.
        db: Database session.
        access_type: The access type the account now has, for a role change.
        backup_codes_remaining: How many unused backup codes are left, for a backup code that was used.
        identity_links_removed: Whether a reset or an administrator's password removed identity-provider links.

    Returns:
        The notification, the websocket message type the caller should push, and
        whether this call created it.

    Raises:
        NotFoundError: When the user no longer exists.
    """
    if users_integration.get_user(user_id, db) is None:
        raise core_exceptions.NotFoundError("User not found")
    options: dict[str, object] = {"change": change}
    if idp_id is not None:
        idp = idp_integration.get_identity_provider(idp_id, db)
        options |= {"idp_id": str(idp_id), "idp_name": idp.name if idp is not None else None}
    if access_type is not None:
        options["access_type"] = access_type
    if backup_codes_remaining is not None:
        options["backup_codes_remaining"] = backup_codes_remaining
    if identity_links_removed:
        options["identity_links_removed"] = True
    return _record_event_notification(
        user_id,
        notifications_constants.NotificationType.ACCOUNT_SECURITY_CHANGED,
        notifications_constants.ACCOUNT_SECURITY_CHANGED_WS_MESSAGE,
        options,
        source_event_id,
        db,
    )


def create_new_device_sign_in_notification(
    user_id: uuid.UUID,
    browser: str,
    operating_system: str,
    ip_address: str,
    source_event_id: str,
    db: Session,
) -> tuple[notifications_schema.NotificationRead, str, bool]:
    """Record the notification that the account was signed in to from a new device.

    Args:
        user_id: The user who signed in, who owns the notification row.
        browser: The browser family the sign-in's user agent names.
        operating_system: The operating-system family the sign-in's user agent names.
        ip_address: The client address of the sign-in.
        source_event_id: Stable durable event identifier.
        db: Database session.

    Returns:
        The notification, the websocket message type the caller should push, and
        whether this call created it.

    Raises:
        NotFoundError: When the user no longer exists.
    """
    if users_integration.get_user(user_id, db) is None:
        raise core_exceptions.NotFoundError("User not found")
    return _record_event_notification(
        user_id,
        notifications_constants.NotificationType.NEW_DEVICE_SIGN_IN,
        notifications_constants.NEW_DEVICE_SIGN_IN_WS_MESSAGE,
        {"browser": browser, "operating_system": operating_system, "ip_address": ip_address},
        source_event_id,
        db,
    )
