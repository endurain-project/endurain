"""Domain event channels owned by the activities module.

Channel names (``event_type`` values) are owned by the domain that publishes
them, not by the platform substrate. ``store_activity``
publishes the fact below; any derived work (thumbnail generation today, and
future computations) reacts by subscribing to the same constant, so producer and
subscribers cannot drift on the string. Convention: ``<domain>.<fact>``, past
tense.

The payload *versions* are owned here for the same reason. Bump a model's
``SCHEMA_VERSION`` (and register an upgrader for the step) whenever a field is
renamed, removed, or given a new meaning — a purely additive optional field does
not need one. See :mod:`jasil.event_versioning` for why in-flight events make
this necessary.
"""

import uuid
from collections.abc import Callable
from typing import Any, ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict, Field

# Published by ``store_activity`` after an activity (and its streams/laps) has
# been persisted, for every ingestion path (upload, Strava, Garmin, bulk).
ACTIVITY_CREATED = "activity.created"

# Published after an already-stored activity's own columns change: the single
# edit, the bulk visibility edit, and provider gear re-assignment. Derived state
# keyed off those columns (feed/visibility caches, search indexes, live client
# updates) is only reconcilable if the change is a fact someone can subscribe to
# — without it the create/delete events describe an activity's birth and death
# but nothing in between, and every consumer would have to poll.
ACTIVITY_UPDATED = "activity.updated"

# Published when the user's edit changes an activity's sport, alongside ``activity.updated``. Its own event so
# what is drawn in the sport's colour (the map thumbnail of the activity and of its multisport activity) is
# redrawn only when the sport changed, not on every edit that sends the type unchanged.
ACTIVITY_SPORT_CHANGED = "activity.sport_changed"

# Published when the user's edit hides an activity from everyone or shows it again, alongside ``activity.updated``.
# Its own event so what reads a user's whole history without the hidden activities (threshold detection) runs only
# when one was hidden or shown, not on every edit that sends the value unchanged.
ACTIVITY_HIDDEN_CHANGED = "activity.hidden_changed"

# Published when the user's edit leaves an activity out of the detected thresholds or counts it again, alongside
# ``activity.updated``. Its own event so threshold detection, which reads the user's whole history, runs only when this
# changed, not on every edit that sends the value unchanged.
ACTIVITY_THRESHOLD_USE_CHANGED = "activity.threshold_use_changed"

# Published when the user's edit changes whether an activity was a race (true, false or not said), alongside
# ``activity.updated``, and not on an edit that sends the value unchanged.
ACTIVITY_RACE_CHANGED = "activity.race_changed"

# Published by the delete-activity route after the activity row (and its
# DB-cascaded children) has been removed, so each subsystem can clean up the
# artifacts it owns — the map thumbnail today, media/search-index/... later —
# without the route knowing who reacts.
ACTIVITY_DELETED = "activity.deleted"

# Published once per accepted bulk visibility edit when durable jobs are enabled; a durable subscriber runs
# it on a worker. Durable-delivery only: without durable jobs the edit runs on the module's in-process pool.
ACTIVITIES_VISIBILITY_EDIT_REQUESTED = "activities.visibility_edit_requested"


def _drop_duplicate_start_time(payload: dict[str, Any]) -> dict[str, Any]:
    """Upgrade a v1 created payload, which carried ``duplicate_start_time``, to v2, which does not."""
    return {key: value for key, value in payload.items() if key != "duplicate_start_time"}


class ActivityCreatedPayload(VersionedPayload):
    """Validated payload for the ``activity.created`` event.

    Subscribers parse the event through
    :func:`jasil.event_versioning.parse_payload`, so a payload written by another
    build is upgraded or loudly refused instead of being silently misread, and a
    malformed one raises (surfacing via retry / dead-letter) instead of quietly
    marking the job complete.

    Attributes:
        activity_id: The stored activity's ID.
        user_id: The owning user's ID (subscribers load the owner's data).
        parent_activity_id: The multisport activity this one is a leg of;
            ``None`` for the multisport activity itself and for any other.
        channel: How the activity arrived (one of the ``SOURCE_CHANNEL_*`` constants); ``None`` when it is not known,
            as for an activity with no provenance and for an event published before the field existed.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 2
    UPGRADERS: ClassVar[dict[int, Callable[[dict[str, Any]], dict[str, Any]]]] = {1: _drop_duplicate_start_time}

    activity_id: uuid.UUID
    user_id: uuid.UUID
    parent_activity_id: uuid.UUID | None = None
    channel: str | None = None


class ActivityDeletedPayload(VersionedPayload):
    """Validated payload for the ``activity.deleted`` event.

    Attributes:
        activity_id: The removed activity's ID.
        file_id: The retained source file row the activity referenced; ``None`` for a leg, an activity with no file
            row and an event published before the row existed.
        user_id: The owning user's ID, so a subscriber can recompute what it derived from the owner's activities;
            ``None`` for an activity without an owner and an event published before the field existed.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    activity_id: uuid.UUID
    file_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None


class ActivityUpdatedPayload(VersionedPayload):
    """Validated payload for the ``activity.updated`` event.

    Attributes:
        activity_id: The updated activity's ID.
        user_id: The owning user's ID (subscribers load the owner's data).
        changed_fields: Names of the activity columns this update wrote, sorted.
            Carried so a subscriber can decide whether the change concerns it at
            all — re-rendering a map thumbnail matters when ``hide_map`` flips
            and not when ``private_notes`` does — without re-reading the row and
            diffing it against state it does not keep.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    activity_id: uuid.UUID
    user_id: uuid.UUID | None = None
    changed_fields: list[str] = Field(default_factory=list)


class ActivitySportChangedPayload(VersionedPayload):
    """Validated payload for the ``activity.sport_changed`` event.

    Attributes:
        activity_id: The activity whose sport changed.
        user_id: The owning user's ID.
        parent_activity_id: The multisport activity it is a leg of, or ``None``.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    activity_id: uuid.UUID
    user_id: uuid.UUID | None = None
    parent_activity_id: uuid.UUID | None = None


class ActivityHiddenChangedPayload(VersionedPayload):
    """Validated payload for the ``activity.hidden_changed`` event.

    Attributes:
        activity_id: The activity that was hidden or shown; the multisport activity, for one, whose legs follow it.
        user_id: The owning user's ID.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    activity_id: uuid.UUID
    user_id: uuid.UUID


class ActivityThresholdUseChangedPayload(VersionedPayload):
    """Validated payload for the ``activity.threshold_use_changed`` event.

    Attributes:
        activity_id: The activity that was left out of the detected thresholds or counts for them again.
        user_id: The owning user's ID.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    activity_id: uuid.UUID
    user_id: uuid.UUID


class ActivityRaceChangedPayload(VersionedPayload):
    """Validated payload for the ``activity.race_changed`` event.

    Attributes:
        activity_id: The activity the owner said was a race, was not one, or no longer says either of.
        user_id: The owning user's ID.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    activity_id: uuid.UUID
    user_id: uuid.UUID


class VisibilityEditRequestedPayload(VersionedPayload):
    """Validated payload for the ``activities.visibility_edit_requested`` event.

    Attributes:
        user_id: The user whose activities are edited.
        job_id: The job the edit records its state against.
        visibility: The visibility to apply: 0 public, 1 followers, 2 private.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
    job_id: uuid.UUID
    visibility: int
