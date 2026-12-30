"""Pydantic schemas for notification entities."""

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Final, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    TypeAdapter,
    field_validator,
)

import core.pagination as core_pagination
import core.timezone as core_timezone
import modules.activities.activity.constants as activity_constants
import modules.notifications.constants as notifications_constants

#: The most notifications one request may mark as read.
MAX_MARK_READ_IDS: Final = 100


class NotificationBase(BaseModel):
    """Base schema for notification data.

    Attributes:
        options: Additional metadata for the notification.
    """

    options: dict[str, Any] | None = Field(
        default=None,
        description="Additional notification metadata",
    )

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
        validate_assignment=True,
    )


class NotificationCreate(NotificationBase):
    """Schema for creating a notification record.

    Attributes:
        type: Type of the notification.
        user_id: FK to user.
        source_event_id: Durable event ID for idempotent creation.
    """

    type: notifications_constants.NotificationType = Field(
        ...,
        description="Type of the notification",
    )
    user_id: uuid.UUID = Field(
        ...,
        description="FK to user",
    )
    source_event_id: str | None = Field(
        default=None,
        max_length=36,
        description="Durable event ID for idempotent creation",
    )


class NotificationOptions(BaseModel):
    """Base of the options a notification type stores.

    Unknown keys are ignored on read, so a stored key the options no longer name does not fail the load.
    """

    model_config = ConfigDict(extra="ignore")


class NoNotificationOptions(NotificationOptions):
    """The options of a notification that carries none."""


class ActivityNotificationOptions(NotificationOptions):
    """Options of a new-activity notification.

    Attributes:
        activity_id: The stored activity.
    """

    activity_id: uuid.UUID = Field(..., description="ID of the activity the notification is about")


class UserReferenceNotificationOptions(NotificationOptions):
    """Options of a notification that names another user.

    Attributes:
        user_id: The user the notification names.
        user_name: That user's name when the notification was created.
        user_username: That user's username when the notification was created.
    """

    user_id: uuid.UUID = Field(..., description="ID of the user the notification names")
    user_name: StrictStr = Field(..., description="Name of that user when the notification was created")
    user_username: StrictStr = Field(..., description="Username of that user when the notification was created")


class ActivityInteractionNotificationOptions(NotificationOptions):
    """Options of a notification that someone liked or commented on an activity.

    Attributes:
        user_id: The user who liked or commented.
        user_name: That user's name when the notification was created.
        user_username: That user's username when the notification was created.
        activity_id: The activity the interaction is on.
    """

    user_id: uuid.UUID = Field(..., description="ID of the user who liked or commented")
    user_name: StrictStr = Field(..., description="Name of that user when the notification was created")
    user_username: StrictStr = Field(..., description="Username of that user when the notification was created")
    activity_id: uuid.UUID = Field(..., description="ID of the activity the interaction is on")


class PersonalRecordNotificationOptions(NotificationOptions):
    """Options of the notification that a new activity beat a personal record.

    The effort itself is not kept: it can change when the activity is edited, and goes when the activity is deleted.

    Attributes:
        activity_id: The new activity.
        record_type: The record it beat, the one that says the most when it beat several.
        record_count: How many records it beat.
    """

    activity_id: uuid.UUID = Field(..., description="ID of the activity that beat the record")
    record_type: activity_constants.RecordType = Field(
        ..., description="The record it beat, the one that says the most when it beat several"
    )
    record_count: StrictInt = Field(..., ge=1, description="Number of records the activity beat")


class StravaTokenExpiredNotificationOptions(NotificationOptions):
    """Options of the notification that a Strava account was unlinked.

    Attributes:
        delete_on: The day the Strava data is deleted when Strava access was revoked; absent when the token was
            only rejected.
    """

    delete_on: date | None = Field(default=None, description="Day the user's Strava data is deleted")


class GarminTokenExpiredNotificationOptions(NotificationOptions):
    """Options of the notification that a Garmin Connect account was unlinked.

    Attributes:
        method: How the account was linked; absent on a notification stored before the method was kept.
    """

    method: Literal["password", "personal_api_key"] | None = Field(
        default=None, description="How Garmin Connect was linked; null when not recorded"
    )


class ProviderSyncFinishedNotificationOptions(NotificationOptions):
    """Options of the notification that a date-range sync of a provider ended.

    Attributes:
        provider: The provider that was synced, named as its jobs name it.
        data: What the sync pulled, activities or health data.
        start_date: First day of the range the user asked for.
        end_date: Last day of that range, inclusive.
        outcome: Whether the sync succeeded or failed.
        error_code: Why it failed, when the sync records a reason.
    """

    provider: StrictStr = Field(
        ..., max_length=32, description="Provider that was synced, such as `garmin`, named as its jobs name it"
    )
    data: Literal["activities", "health"] = Field(..., description="What the sync pulled")
    start_date: date = Field(..., description="First day of the range")
    end_date: date = Field(..., description="Last day of the range, inclusive")
    outcome: Literal["succeeded", "failed"] = Field(..., description="Whether the sync succeeded or failed")
    error_code: StrictStr | None = Field(default=None, description="Why the sync failed, when it records a reason")


class BulkImportFinishedNotificationOptions(NotificationOptions):
    """Options of the notification that a bulk import ended.

    Attributes:
        import_source: How the imported files were laid out: plain activity files or a provider's export.
        outcome: Whether the import ran to its end or failed as a whole.
        error_code: Why it failed as a whole.
        files_imported: Files that added something.
        files_skipped: Files that added nothing, because everything in them was already stored.
        files_failed: Files that could not be imported.
    """

    import_source: Literal["generic", "strava", "garmin"] = Field(
        ..., description="How the imported files were laid out: plain activity files or a provider's export"
    )
    outcome: Literal["succeeded", "failed"] = Field(
        ..., description="Whether the import ran to its end, even with files that failed, or failed as a whole"
    )
    error_code: StrictStr | None = Field(default=None, description="Why the import failed as a whole")
    files_imported: StrictInt = Field(..., ge=0, description="Files that added something")
    files_skipped: StrictInt = Field(..., ge=0, description="Files whose activities were all already stored")
    files_failed: StrictInt = Field(..., ge=0, description="Files that could not be imported")


class IdpLinkedNotificationOptions(NotificationOptions):
    """Options of the notification that a sign-in provider was linked.

    Attributes:
        idp_id: The linked identity provider.
        idp_name: Its name, or None when it was deleted since.
    """

    idp_id: uuid.UUID = Field(..., description="ID of the linked identity provider")
    idp_name: StrictStr | None = Field(default=None, description="Name of the provider, when it still exists")


class AccountSecurityChangedNotificationOptions(NotificationOptions):
    """Options of the notification that a security setting of the account changed.

    Attributes:
        change: The kind of change.
        idp_id: The identity provider concerned, for an unlink.
        idp_name: Its name, or None when it was deleted since.
        access_type: The access type the account now has, for a role change.
        backup_codes_remaining: How many unused backup codes are left, for a backup code that was used.
        identity_links_removed: Whether a reset or an administrator's password removed sign-in provider links.
    """

    change: StrictStr = Field(..., description="Kind of security change")
    idp_id: uuid.UUID | None = Field(default=None, description="ID of the identity provider concerned")
    idp_name: StrictStr | None = Field(default=None, description="Name of the provider, when it still exists")
    access_type: StrictStr | None = Field(default=None, description="Access type the account now has")
    backup_codes_remaining: StrictInt | None = Field(default=None, description="Unused backup codes left")
    identity_links_removed: StrictBool | None = Field(
        default=None, description="Whether the new password also removed the account's sign-in provider links"
    )


class NewDeviceSignInNotificationOptions(NotificationOptions):
    """Options of the notification that the account was signed in to from a new device.

    Attributes:
        browser: The browser family of the sign-in.
        operating_system: The operating-system family of the sign-in.
        ip_address: The client address of the sign-in.
    """

    browser: StrictStr = Field(..., description="Browser family of the sign-in")
    operating_system: StrictStr = Field(..., description="Operating-system family of the sign-in")
    ip_address: StrictStr = Field(..., description="Client address of the sign-in")


class _NotificationReadBase(BaseModel):
    """What every stored notification carries.

    Attributes:
        id: Unique notification identifier.
        user_id: FK to user.
        read: Whether the notification has been read.
        created_at: Timestamp of creation.
    """

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(..., description="Unique notification ID")
    user_id: uuid.UUID = Field(
        ...,
        description="FK to user",
    )
    read: StrictBool = Field(
        default=False,
        description="Whether notification is read",
    )
    created_at: datetime = Field(..., description="Timestamp of creation")

    @field_validator("created_at")
    @classmethod
    def normalize_created_at(cls, value: datetime) -> datetime:
        """Normalize created_at to a UTC-aware datetime.

        JSON output is then a full ISO 8601 timestamp with a UTC
        offset, which the frontend needs to compute relative times.

        Args:
            value: The datetime value to normalize.

        Returns:
            UTC-aware datetime.
        """
        return core_timezone.to_utc_aware(value)


_Type = notifications_constants.NotificationType


class ActivityNotificationRead(_NotificationReadBase):
    """A new-activity notification."""

    type: Literal[_Type.NEW_ACTIVITY] = Field(..., description="Type of the notification")
    options: ActivityNotificationOptions


class UserReferenceNotificationRead(_NotificationReadBase):
    """A follow-request, follow-accepted, sign-up-approval or admin-promoted notification, which names a user."""

    type: Literal[
        _Type.NEW_FOLLOWER_REQUEST,
        _Type.NEW_FOLLOWER_REQUEST_ACCEPTED,
        _Type.ADMIN_NEW_SIGN_UP_APPROVAL_REQUEST,
        _Type.ADMIN_USER_PROMOTED,
    ] = Field(..., description="Type of the notification")
    options: UserReferenceNotificationOptions


class ActivityInteractionNotificationRead(_NotificationReadBase):
    """A like or comment notification, which names the user and the activity."""

    type: Literal[_Type.ACTIVITY_LIKE, _Type.ACTIVITY_COMMENT] = Field(..., description="Type of the notification")
    options: ActivityInteractionNotificationOptions


class PersonalRecordNotificationRead(_NotificationReadBase):
    """A personal-record notification."""

    type: Literal[_Type.PERSONAL_RECORD] = Field(..., description="Type of the notification")
    options: PersonalRecordNotificationOptions


class AccountNoticeNotificationRead(_NotificationReadBase):
    """A Strava-data-deleted notification, which carries no options."""

    type: Literal[_Type.STRAVA_DATA_DELETED] = Field(..., description="Type of the notification")
    options: NoNotificationOptions


class GarminTokenExpiredNotificationRead(_NotificationReadBase):
    """A Garmin-unlinked notification."""

    type: Literal[_Type.GARMIN_TOKEN_EXPIRED] = Field(..., description="Type of the notification")
    options: GarminTokenExpiredNotificationOptions


class ProviderSyncFinishedNotificationRead(_NotificationReadBase):
    """A date-range-sync-finished notification."""

    type: Literal[_Type.PROVIDER_SYNC_FINISHED] = Field(..., description="Type of the notification")
    options: ProviderSyncFinishedNotificationOptions


class BulkImportFinishedNotificationRead(_NotificationReadBase):
    """A bulk-import-finished notification."""

    type: Literal[_Type.BULK_IMPORT_FINISHED] = Field(..., description="Type of the notification")
    options: BulkImportFinishedNotificationOptions


class StravaTokenExpiredNotificationRead(_NotificationReadBase):
    """A Strava-unlinked notification."""

    type: Literal[_Type.STRAVA_TOKEN_EXPIRED] = Field(..., description="Type of the notification")
    options: StravaTokenExpiredNotificationOptions


class IdpLinkedNotificationRead(_NotificationReadBase):
    """A sign-in-provider-linked notification."""

    type: Literal[_Type.IDP_LINKED] = Field(..., description="Type of the notification")
    options: IdpLinkedNotificationOptions


class AccountSecurityChangedNotificationRead(_NotificationReadBase):
    """A security-setting-changed notification."""

    type: Literal[_Type.ACCOUNT_SECURITY_CHANGED] = Field(..., description="Type of the notification")
    options: AccountSecurityChangedNotificationOptions


class NewDeviceSignInNotificationRead(_NotificationReadBase):
    """A new-device-sign-in notification."""

    type: Literal[_Type.NEW_DEVICE_SIGN_IN] = Field(..., description="Type of the notification")
    options: NewDeviceSignInNotificationOptions


#: A stored notification. ``type`` decides which options it carries.
NotificationRead = Annotated[
    ActivityNotificationRead
    | UserReferenceNotificationRead
    | ActivityInteractionNotificationRead
    | PersonalRecordNotificationRead
    | AccountNoticeNotificationRead
    | GarminTokenExpiredNotificationRead
    | ProviderSyncFinishedNotificationRead
    | BulkImportFinishedNotificationRead
    | StravaTokenExpiredNotificationRead
    | IdpLinkedNotificationRead
    | AccountSecurityChangedNotificationRead
    | NewDeviceSignInNotificationRead,
    Field(discriminator="type"),
]


class NotificationPage(core_pagination.CursorPage[NotificationRead]):
    """One keyset slice of the caller's notifications.

    The list takes inserts at the head, so offset paging would repeat and skip rows across requests.
    """


NOTIFICATION_READ_ADAPTER: TypeAdapter[NotificationRead] = TypeAdapter(NotificationRead)


class NotificationUnreadCount(BaseModel):
    """The number of notifications a user has not read.

    Attributes:
        count: Number of unread notifications.
    """

    model_config = ConfigDict(extra="forbid")

    count: StrictInt = Field(..., ge=0, description="Number of unread notifications")


class NotificationsMarkRead(BaseModel):
    """The notifications to mark as read.

    Attributes:
        ids: The notifications to mark; each must be one of the caller's.
    """

    model_config = ConfigDict(extra="forbid")

    ids: list[uuid.UUID] = Field(
        ..., min_length=1, max_length=MAX_MARK_READ_IDS, description="IDs of the notifications to mark as read"
    )
