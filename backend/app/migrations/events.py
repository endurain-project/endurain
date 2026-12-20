"""Domain event channel names owned by the application's data migrations."""

from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

# Published at every API start and every hour while activities are below the current analysis version, to queue one
# pass of the reprocess for a worker.
ACTIVITY_REPROCESS_REQUESTED = "migrations.activity_reprocess_requested"


class ActivityReprocessRequestedPayload(VersionedPayload):
    """Validated payload for the ``migrations.activity_reprocess_requested`` event.

    The request names no activity: the pass walks the activities that are due.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1


# Published at every API start, every hour and when the reprocess walk ends, while the merge of the activities of one
# effort stored before v0.22 is not executed and no activity is below the current analysis version, to queue one pass
# of the merge for a worker.
ACTIVITY_MERGE_REQUESTED = "migrations.activity_merge_requested"


class ActivityMergeRequestedPayload(VersionedPayload):
    """Validated payload for the ``migrations.activity_merge_requested`` event.

    The request names no user: the pass walks the users from where the walk stands.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1


# Published at every API start and every hour while the heatmap track backfill is not executed, to queue one pass of it
# for a worker.
ACTIVITY_HEATMAP_TRACKS_REQUESTED = "migrations.activity_heatmap_tracks_requested"


class ActivityHeatmapTracksRequestedPayload(VersionedPayload):
    """Validated payload for the ``migrations.activity_heatmap_tracks_requested`` event.

    The request names no activity: the pass walks the samples that have no track from where the walk stands.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1


# Published at every API start and every hour while samples stored before the track overview may lack theirs, to queue
# one pass of the walk that computes them for a worker.
TRACK_OVERVIEWS_REQUESTED = "migrations.track_overviews_requested"


class TrackOverviewsRequestedPayload(VersionedPayload):
    """Validated payload for the ``migrations.track_overviews_requested`` event.

    The request names no activity: the pass walks the samples from where the walk stands.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1


# Published at every API start and every hour while the thumbnails stored before they were drawn in the colours of their
# sports may be left, to queue one pass of the walk that draws them again for a worker.
THUMBNAIL_COLORS_REQUESTED = "migrations.thumbnail_colors_requested"


class ThumbnailColorsRequestedPayload(VersionedPayload):
    """Validated payload for the ``migrations.thumbnail_colors_requested`` event.

    The request names no activity: the pass walks the thumbnails from where the walk stands.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1


# Published at every API start and every hour while the activities stored before the training load may have no effort
# yet, to queue one pass of the walk that computes them for a worker.
TRAINING_EFFORTS_REQUESTED = "migrations.training_efforts_requested"


class TrainingEffortsRequestedPayload(VersionedPayload):
    """Validated payload for the ``migrations.training_efforts_requested`` event.

    The request names no activity: the pass walks the activities from where the walk stands.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1


# Published at every API start, every hour and when the peaks walk ends, while samples stored before the peaks may lack
# theirs, to queue one pass of the walk that computes them for a worker.
ACTIVITY_PEAKS_REQUESTED = "migrations.activity_peaks_requested"


class ActivityPeaksRequestedPayload(VersionedPayload):
    """Validated payload for the ``migrations.activity_peaks_requested`` event.

    The request names no activity: the pass walks the samples that have no peaks from where the walk stands.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1


# Published at every API start, every hour and when the merge, the peaks walk, the efforts walk or the heart-rate
# sources walk ends, while the detected training thresholds of the activities stored before v0.23 are not settled and no
# walk they read is pending, to queue one pass of the detection for a worker.
THRESHOLD_DETECTION_REQUESTED = "migrations.threshold_detection_requested"


class ThresholdDetectionRequestedPayload(VersionedPayload):
    """Validated payload for the ``migrations.threshold_detection_requested`` event.

    The request names no user: the pass walks the users from where the walk stands.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1


# Published at every API start, every hour and when the reprocess ends, while the activity files stored before v0.23
# may be left uncompressed and no activity waits for the reprocess, to queue one pass of the walk that compresses them
# for a worker.
ACTIVITY_FILE_COMPRESSION_REQUESTED = "migrations.activity_file_compression_requested"


class ActivityFileCompressionRequestedPayload(VersionedPayload):
    """Validated payload for the ``migrations.activity_file_compression_requested`` event.

    The request names no file: the pass walks the retained files that are not compressed from where the walk stands.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1


# Published at every API start and every hour while the activities stored before the heart-rate source may lack the one
# their retained file names, to queue one pass of the walk that reads the files for a worker.
ACTIVITY_HEART_RATE_SOURCES_REQUESTED = "migrations.activity_heart_rate_sources_requested"


class ActivityHeartRateSourcesRequestedPayload(VersionedPayload):
    """Validated payload for the ``migrations.activity_heart_rate_sources_requested`` event.

    The request names no activity: the pass walks the activities from where the walk stands.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1
