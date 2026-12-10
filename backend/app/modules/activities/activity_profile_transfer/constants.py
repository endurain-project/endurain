"""Domain constants for the activities' section of a profile archive."""

import modules.activities.activity.constants as activity_constants

#: Name of the activities section, also the key of the ids it would publish.
PROFILE_ARCHIVE_KEY = "activities"

#: Archive entry holding the exported activities.
ACTIVITIES_PATH = "data/activities.json"

#: Archive folder holding each activity's retained source file, keyed ``{activity_id}{ext}``.
ACTIVITY_FILES_FOLDER = "activity_files/"

#: Archive folder holding each activity's media, keyed ``{activity_id}_{suffix}{ext}``.
ACTIVITY_MEDIA_FOLDER = "activity_media/"

#: Fields an archived activity carries that a read resolves for the viewer, the ones the archive holds as their own
#: component, and ``import_info``, which an archive of an older release carries; they are dropped on import.
ACTIVITY_READ_FIELDS = frozenset({"map_thumbnail_url", "media", "social", "sources", "import_info"})

#: The field of an archived activity that names the multisport activity it is a leg of; the import remaps it.
ACTIVITY_PARENT_FIELD = "parent_activity_id"

#: The key of the sources contribution in the batch's component records.
SOURCES_COMPONENT_KEY = "sources"

#: The source an archived provider id stands for, with the archived field it is read from and the source's precedence.
PROVIDER_ID_SOURCES = (
    (activity_constants.SOURCE_KIND_STRAVA, "strava_activity_id", activity_constants.SOURCE_PRECEDENCE_API),
    (
        activity_constants.SOURCE_KIND_GARMIN,
        "garminconnect_activity_id",
        activity_constants.SOURCE_PRECEDENCE_DEVICE_FILE,
    ),
)

#: The field of an archived activity, written before sources existed, whose ``strava_activity_id`` names the Strava
#: activity a Strava export import listed the file under.
ACTIVITY_IMPORT_INFO_FIELD = "import_info"
