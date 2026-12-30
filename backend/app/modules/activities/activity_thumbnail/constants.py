"""Domain constants for activity thumbnails."""

from typing import Final

#: Storage area (domain-owned namespace) activity thumbnails live under. On ``local``
#: it maps to ``{DATA_DIR}/activity_thumbnails``; on S3 it is the object key prefix.
THUMBNAIL_STORAGE_AREA = "activity_thumbnails"

#: Seconds one backfill pass renders thumbnails for, the one it is on finished. Below the longest a durable job runs.
BACKFILL_TIME_BUDGET_SECONDS: Final[float] = 600.0
