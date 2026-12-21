"""Storage addressing and lifecycle constants of the retained activity source files."""

from datetime import timedelta
from enum import StrEnum

#: Domain-owned storage namespace for activity source files. Retained files live
#: under ``files/`` (and, until the file compression walk moves them, ``processed/``)
#: and staged uploads under ``upload_staging/``; all share the area, so it is stated
#: once and the ingestion package imports it rather than repeating the string.
ACTIVITY_FILE_STORAGE_AREA = "activity_files"

#: The key root of a retained file.
FILE_KEY_PREFIX = "files"

#: The key root of the files stored before v0.22, which the file compression walk moves to ``files/`` and then clears.
PROCESSED_KEY_PREFIX = "processed"

#: A ``pending`` row older than this is a crashed upload, which the daily sweep resolves.
SWEEP_MIN_AGE = timedelta(days=1)

#: How far back the daily sweep reads the deletion tombstones for a file whose cleanup event was lost. Several days,
#: so a sweep that was skipped for a few days still finds them; the tombstones are kept far longer
#: (``core_sync.TOMBSTONE_RETENTION``).
DELETION_WINDOW = timedelta(days=7)

#: The most rows one sweep step or user erasure handles at a time.
BATCH_SIZE = 500


class ActivityFileState(StrEnum):
    """Where a retained file row is in its life.

    Attributes:
        PENDING: The row exists and its blob is being, or was, written; no activity references it yet.
        ATTACHED: An activity references it.
        DELETING: Its last activity is gone; the blob and then the row are being deleted.
    """

    PENDING = "pending"
    ATTACHED = "attached"
    DELETING = "deleting"
