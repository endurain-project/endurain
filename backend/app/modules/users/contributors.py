"""Typed callbacks the users namespace asks composition to install.

Deleting an account must erase the data other modules keep about the user, and creating or editing one
must stage the data other modules keep per user. Those modules sit above users (activities consumes the
users surface), so users states what it needs and ``app/module_registry.py`` installs the answers.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

import jasil.providers as platform_providers
from sqlalchemy.orm import Session

#: ``(user_id, limit, db)`` -> stages the deletion of up to ``limit`` activities the user owns and returns
#: how many it touched; the caller commits and repeats until it returns 0. Going through the owning module
#: is what lets it clean up the blobs stored per activity.
ActivitiesEraser = Callable[[uuid.UUID, int, Session], int]

#: ``(user_id, db)`` -> stages the deletion of every notification, whoever owns it, that names the user; the
#: caller commits.
NotificationsEraser = Callable[[uuid.UUID, Session], None]

#: ``(user_id, storage)`` -> removes files other modules stored for the user. Housekeeping that
#: runs after the deletion is committed, so it logs a failure instead of raising.
StagedFilesEraser = Callable[[uuid.UUID, platform_providers.StorageProvider], None]

#: ``(user_id, storage, time_budget)`` -> removes the files other modules keep for the user, and the rows that name
#: them, until none are left or the time budget in seconds (``None`` for none) is spent; returns whether files may be
#: left. Runs before the user row is deleted, so a failure propagates and the deletion runs again.
OwnedFilesEraser = Callable[[uuid.UUID, platform_providers.StorageProvider, float | None], bool]

#: ``(user_id, db)`` -> stages the per-user rows another module keeps for a newly created user; never commits, so the
#: rows land in the creating transaction. What it returns is ignored.
NewUserStager = Callable[[uuid.UUID, Session], object]

#: ``(user_id, height_cm, db)`` -> stages the recalculation of what other modules derive from the user's
#: height (``None`` when unknown); never commits.
HeightChangeStager = Callable[[uuid.UUID, float | None, Session], None]


class FollowCounts(Protocol):
    """Accepted follower and following counts visible to a profile viewer."""

    @property
    def followers(self) -> int:
        """Number of accepted followers."""
        ...

    @property
    def following(self) -> int:
        """Number of accepted followees."""
        ...


#: ``(target_user_id, requester_user_id, db)`` -> the target's accepted network counts, or ``None`` when the
#: network is private to the requester.
FollowCountsReader = Callable[[uuid.UUID, uuid.UUID, Session], FollowCounts | None]


class StravaStatus(Protocol):
    """What the profile shows of the user's Strava link."""

    @property
    def is_linked(self) -> bool:
        """Whether Strava is linked."""
        ...

    @property
    def revoked_at(self) -> datetime | None:
        """When Strava refused the refresh token, ``None`` while access is intact."""
        ...

    @property
    def data_deletion_at(self) -> datetime | None:
        """When the Strava data is deleted unless the user relinks, ``None`` while access is intact."""
        ...


#: ``(user_id, db)`` -> the user's Strava status for the profile.
StravaStatusReader = Callable[[uuid.UUID, Session], StravaStatus]


class GarminStatus(Protocol):
    """What the profile shows of the user's Garmin Connect link."""

    @property
    def is_linked(self) -> bool:
        """Whether Garmin Connect is linked."""
        ...

    @property
    def link_method(self) -> Literal["password", "personal_api_key"] | None:
        """How Garmin Connect is linked, ``None`` while it is not."""
        ...


#: ``(user_id, db)`` -> the user's Garmin Connect status for the profile.
GarminStatusReader = Callable[[uuid.UUID, Session], GarminStatus]

#: ``(user_id, db)`` -> how many bytes the user's activity media takes.
MediaUsageReader = Callable[[uuid.UUID, Session], int]


@dataclass(frozen=True, kw_only=True)
class UserErasers:
    """The erasures composition installs for the users namespace.

    Attributes:
        delete_activities: Stages the deletion of a batch of a user's activities and their stored files.
        delete_notifications: Stages the deletion of the notifications, owned by anyone, that name the user.
        delete_activity_files: Removes the user's retained activity files and their rows, once the activities are gone.
        delete_staged_files: Removes the archives staged for the user's profile export and imports.
        delete_bulk_import_errors: Removes the failed bulk-import files kept for the user.
    """

    delete_activities: ActivitiesEraser
    delete_notifications: NotificationsEraser
    delete_activity_files: OwnedFilesEraser
    delete_staged_files: StagedFilesEraser
    delete_bulk_import_errors: StagedFilesEraser


@dataclass(frozen=True, kw_only=True)
class UserLifecycleHooks:
    """The staging composition installs for a user's creation and edits.

    Attributes:
        new_user_stagers: Each stages the per-user rows one module keeps for a new user.
        stage_height_change: Stages the recalculation of values derived from the user's height.
    """

    new_user_stagers: tuple[NewUserStager, ...]
    stage_height_change: HeightChangeStager


@dataclass(frozen=True, kw_only=True)
class ProfileReaders:
    """The reads composition installs for the profile overview.

    Attributes:
        follow_counts: Reads the profile owner's accepted follower and following counts.
        strava_status: Reads the profile owner's Strava link status and Strava application version.
        garmin_status: Reads the profile owner's Garmin Connect link status and how it is linked.
        media_usage: Reads how many bytes a user's activity media takes.
    """

    follow_counts: FollowCountsReader
    strava_status: StravaStatusReader
    garmin_status: GarminStatusReader
    media_usage: MediaUsageReader
