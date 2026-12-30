"""Internal activity-media contract: the persisted record.

Separate from ``schema.py`` (the API read model) for the reason
:mod:`modules.activities.activity.contracts` states: this is an **inter-module
interface**, not an HTTP shape. It carries the ``StorageProvider`` key, which the
persistence layer, the deletion cleanup, and the profile export/import all need,
and which a client has no use for — it is not an address and cannot be fetched.

Keeping the two apart is what lets the read model declare ``id`` and ``url`` as
required. While one class served as read response, CRUD return type, export DTO
*and* import input, both had to be nullable to satisfy the write paths, so every
reader had to null-check fields that are in fact always present on a read.
"""

import uuid

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

import modules.activities.activity.schema as activity_schema

#: A media content hash: the SHA-256 of the bytes as 64 lowercase hex characters (``core.hashing.sha256_hex``).
CONTENT_HASH_PATTERN = r"^[0-9a-f]{64}$"


class ActivityMediaCapture(BaseModel):
    """Where and when a photo was taken, each ``None`` when its file did not say.

    Attributes:
        latitude: Latitude in degrees.
        longitude: Longitude in degrees.
        taken_at: When it was taken.
    """

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    taken_at: AwareDatetime | None = None


class ActivityMediaCreate(ActivityMediaCapture):
    """The fields needed to persist a new media row.

    Carries no ``id``, because an unsaved row has none. Separate from
    :class:`ActivityMediaRecord` so that class can require one — a single type
    spanning both states forces every reader of a *stored* record to null-check
    an id that is in fact always present.

    Attributes:
        media_path: The ``StorageProvider`` key the blob was saved under.
        media_type: Media kind.
        content_hash: SHA-256 of the media bytes as 64 lowercase hex characters,
            when known. Restoring it keeps a re-import of the same photo a no-op.
    """

    media_path: str = Field(min_length=1, max_length=250)
    media_type: activity_schema.StoredMediaType
    content_hash: str | None = Field(default=None, pattern=CONTENT_HASH_PATTERN)


class ActivityMediaRecord(ActivityMediaCapture):
    """A stored activity media row, as persisted and as archived.

    Attributes:
        id: Row id. Always present — this type only describes a stored row.
        activity_id: The activity the media belongs to.
        media_path: The ``StorageProvider`` key the blob is stored under
            (``{activity_id}_{uuid}{ext}``). Not a filesystem path and not
            servable; :func:`modules.activities.activity_media.signing.media_url`
            turns it into an address.
        media_type: Media kind.
        content_hash: SHA-256 of the media bytes, when known. Used to no-op a
            re-import of the same photo (a retried upload, or a Strava
            bulk-export re-run); ``None`` for rows stored before this existed.
    """

    id: uuid.UUID
    activity_id: uuid.UUID
    media_path: str = Field(min_length=1, max_length=250)
    media_type: activity_schema.StoredMediaType
    content_hash: str | None = Field(default=None, max_length=64)
