"""Activity type mappings shared across the activities module.

The id↔name maps have a single, dependency-free home that any submodule (crud,
dependencies, summaries, the file-import parsers) can import without pulling in
the ingestion/parsing machinery.
"""

from datetime import timedelta
from enum import StrEnum
from typing import Literal, get_args

import modules.gears.gear.schema as gears_schema
from core.stored_enum import StoredStrEnum


class ActivityVisibility(StoredStrEnum):
    """Who may see an activity; ``stored`` is the integer in ``activities.visibility``.

    Attributes:
        PUBLIC: Anyone, including unauthenticated viewers of public links.
        FOLLOWERS: Accepted followers of the owner.
        PRIVATE: The owner only.
    """

    PUBLIC = ("public", 0)
    FOLLOWERS = ("followers", 1)
    PRIVATE = ("private", 2)


class MediaType(StoredStrEnum):
    """The kind of an activity media item; ``stored`` is the integer in ``activity_media.media_type``.

    Attributes:
        PHOTO: A photo.
    """

    PHOTO = ("photo", 1)


class ActivityType(StoredStrEnum):
    """The sport an activity records; ``stored`` is the integer in ``activities.activity_type``.

    ``label`` is the English name used for generated activity names and the type catalogue.
    """

    RUN = ("run", 1, "Run")
    TRAIL_RUN = ("trail_run", 2, "Trail run")
    VIRTUAL_RUN = ("virtual_run", 3, "Virtual run")
    RIDE = ("ride", 4, "Ride")
    GRAVEL_RIDE = ("gravel_ride", 5, "Gravel ride")
    MTB_RIDE = ("mtb_ride", 6, "MTB ride")
    VIRTUAL_RIDE = ("virtual_ride", 7, "Virtual ride")
    LAP_SWIMMING = ("lap_swimming", 8, "Lap swimming")
    OPEN_WATER_SWIMMING = ("open_water_swimming", 9, "Open water swimming")
    WORKOUT = ("workout", 10, "Workout")
    WALK = ("walk", 11, "Walk")
    HIKE = ("hike", 12, "Hike")
    ROWING = ("rowing", 13, "Rowing")
    YOGA = ("yoga", 14, "Yoga")
    ALPINE_SKI = ("alpine_ski", 15, "Alpine ski")
    NORDIC_SKI = ("nordic_ski", 16, "Nordic ski")
    SNOWBOARD = ("snowboard", 17, "Snowboard")
    TRANSITION = ("transition", 18, "Transition")
    STRENGTH_TRAINING = ("strength_training", 19, "Strength training")
    CROSSFIT = ("crossfit", 20, "Crossfit")
    TENNIS = ("tennis", 21, "Tennis")
    TABLE_TENNIS = ("table_tennis", 22, "TableTennis")
    BADMINTON = ("badminton", 23, "Badminton")
    SQUASH = ("squash", 24, "Squash")
    RACQUETBALL = ("racquetball", 25, "Racquetball")
    PICKLEBALL = ("pickleball", 26, "Pickleball")
    COMMUTING_RIDE = ("commuting_ride", 27, "Commuting ride")
    INDOOR_RIDE = ("indoor_ride", 28, "Indoor ride")
    MIXED_SURFACE_RIDE = ("mixed_surface_ride", 29, "Mixed surface ride")
    WINDSURF = ("windsurf", 30, "Windsurf")
    INDOOR_WALK = ("indoor_walk", 31, "Indoor walking")
    STAND_UP_PADDLING = ("stand_up_paddling", 32, "Stand up paddling")
    SURF = ("surf", 33, "Surf")
    TRACK_RUN = ("track_run", 34, "Track run")
    EBIKE_RIDE = ("ebike_ride", 35, "E-Bike ride")
    EBIKE_MOUNTAIN_RIDE = ("ebike_mountain_ride", 36, "E-Mountain Bike ride")
    ICE_SKATE = ("ice_skate", 37, "Ice Skate")
    SOCCER = ("soccer", 38, "Soccer")
    PADEL = ("padel", 39, "Padel")
    TREADMILL_RUN = ("treadmill_run", 40, "Treadmill")
    CARDIO_TRAINING = ("cardio_training", 41, "Cardio training")
    KAYAKING = ("kayaking", 42, "Kayaking")
    SAILING = ("sailing", 43, "Sailing")
    SNOW_SHOEING = ("snow_shoeing", 44, "Snow shoeing")
    INLINE_SKATING = ("inline_skating", 45, "Inline skating")
    HIIT = ("hiit", 46, "HIIT")
    JUMP_ROPE = ("jump_rope", 47, "Jump rope")
    MULTISPORT = ("multisport", 48, "Multisport")
    ROCK_CLIMBING = ("rock_climbing", 49, "Rock climbing")
    INDOOR_CLIMBING = ("indoor_climbing", 50, "Indoor climbing")
    BOULDERING = ("bouldering", 51, "Bouldering")
    MOUNTAINEERING = ("mountaineering", 52, "Mountaineering")
    KITESURF = ("kitesurf", 53, "Kitesurf")


class CaloriesMethod(StoredStrEnum):
    """Where an activity's calories came from; ``stored`` is the integer in ``activities.calories_method``.

    The stored integers rise as the method gets less direct, so the largest of a multisport activity's legs is the
    method of their sum.

    Attributes:
        RECORDED: The file, the provider or the athlete the activity came from.
        POWER: Estimated from the average power and the active time.
        HEART_RATE: Estimated from the average heart rate and the owner's weight, age and sex.
        MET: Estimated from the activity type's metabolic equivalent, the owner's weight and the active time.
    """

    RECORDED = ("recorded", 1)
    POWER = ("power", 2)
    HEART_RATE = ("heart_rate", 3)
    MET = ("met", 4)


class HeartRateSource(StoredStrEnum):
    """The heart-rate sensors an activity file says were in use; ``stored`` is the integer the database keeps.

    It tells which sensors were connected, not which one each heartbeat was read from.

    Attributes:
        EXTERNAL: A sensor paired with the recording device.
        WRIST: The recording device's own optical sensor alone.
        MIXED: An external sensor for part of the file and the device's own sensor alone for another part.
    """

    EXTERNAL = ("external", 1)
    WRIST = ("wrist", 2)
    MIXED = ("mixed", 3)


class PoolLengthUnit(StoredStrEnum):
    """The unit a pool is measured in, as its owner set it on the device; ``stored`` is the integer the database keeps.

    Attributes:
        METRES: A pool of whole metres, such as 25 m.
        YARDS: A pool of whole yards, such as 25 yd (22.86 m).
    """

    METRES = ("metres", 1)
    YARDS = ("yards", 2)


class SwimStroke(StoredStrEnum):
    """The stroke of a pool length or of a whole swim; ``stored`` is the FIT ``swim_stroke`` code.

    Attributes:
        FREESTYLE: Freestyle.
        BACKSTROKE: Backstroke.
        BREASTSTROKE: Breaststroke.
        BUTTERFLY: Butterfly.
        DRILL: A drill, which a device times without counting strokes.
        MIXED: More than one stroke.
        IM: Individual medley.
    """

    FREESTYLE = ("freestyle", 0)
    BACKSTROKE = ("backstroke", 1)
    BREASTSTROKE = ("breaststroke", 2)
    BUTTERFLY = ("butterfly", 3)
    DRILL = ("drill", 4)
    MIXED = ("mixed", 5)
    IM = ("im", 6)


#: The ``hide_*`` flag of the metric each estimate is worked out from. The estimate gives the metric back, so it is
#: withheld with it.
CALORIES_METHOD_HIDE_FLAGS: dict[CaloriesMethod, str] = {
    CaloriesMethod.POWER: "hide_power",
    CaloriesMethod.HEART_RATE: "hide_hr",
}


#: The name an activity is stored under when its file or provider gives it none.
#: The sync type of an activity, as ``GET /sync`` names it.
SYNC_TYPE = "activity"

DEFAULT_ACTIVITY_NAME = "Workout"

#: Where an activity's data came from, as ``activity_sources.kind`` stores it. ``unknown`` is an activity's source
#: when nothing identifies where its recording came from (an activity restored from an archive with no ids and no
#: file, one stored before sources existed with neither, an import with nothing to identify it): it has no identity,
#: so it never matches a re-import, and it is not Strava's, so the activity is never taken for live Strava data.
#: ``manual`` is an activity the athlete entered by hand, with no recording: it has no identity either, and a recording
#: of the same effort replaces its numbers.
SOURCE_KIND_FILE = "file"
SOURCE_KIND_GARMIN = "garmin"
SOURCE_KIND_STRAVA = "strava"
SOURCE_KIND_UNKNOWN = "unknown"
SOURCE_KIND_MANUAL = "manual"
#: Every kind, as a schema field accepts it.
SourceKind = Literal["file", "garmin", "strava", "unknown", "manual"]
SOURCE_KINDS: tuple[str, ...] = get_args(SourceKind)
#: The kinds that carry neither an external id nor a file hash, so no identity matches a re-import.
IDENTITYLESS_SOURCE_KINDS: frozenset[str] = frozenset({SOURCE_KIND_UNKNOWN, SOURCE_KIND_MANUAL})

#: How a source reached its activity, as ``activity_sources.channel`` stores it: an upload, a bulk import, a Strava
#: sync, a Garmin Connect sync or a manual entry. A channel says how the source arrived; the kind above says what
#: identifies it, and a kind can arrive by several channels (a file by upload or by bulk import). A Garmin or Strava
#: source whose arrival was not recorded is taken to have come through that provider's sync
#: (:data:`SYNC_CHANNEL_BY_KIND`); any other is ``None`` when it is not known: an activity restored from an archive that
#: does not record it, or one stored before channels were recorded.
SOURCE_CHANNEL_UPLOAD = "upload"
SOURCE_CHANNEL_BULK_IMPORT = "bulk_import"
SOURCE_CHANNEL_STRAVA_SYNC = "strava_sync"
SOURCE_CHANNEL_GARMIN_SYNC = "garmin_sync"
SOURCE_CHANNEL_MANUAL = "manual"
#: Every channel, as a schema field accepts it.
SourceChannel = Literal["upload", "bulk_import", "strava_sync", "garmin_sync", "manual"]
SOURCE_CHANNELS: tuple[str, ...] = get_args(SourceChannel)

#: The channel of a provider's source whose arrival was not recorded: its provider's sync.
SYNC_CHANNEL_BY_KIND: dict[str, str] = {
    SOURCE_KIND_GARMIN: SOURCE_CHANNEL_GARMIN_SYNC,
    SOURCE_KIND_STRAVA: SOURCE_CHANNEL_STRAVA_SYNC,
}

#: How much a source's data is trusted: a device file (a FIT upload, the Garmin sync) over a generic file (TCX, GPX)
#: over the Strava API's streams over a manual entry. A source with a higher precedence is the better record of the same
#: effort: a manual entry is replaced by any recording that can recompute it. An unknown source ranks with a device
#: file, so an activity of unknown origin is never replaced.
SOURCE_PRECEDENCE_DEVICE_FILE = 2
SOURCE_PRECEDENCE_GENERIC_FILE = 1
SOURCE_PRECEDENCE_API = 0
SOURCE_PRECEDENCE_MANUAL = -1
SOURCE_PRECEDENCE_UNKNOWN = SOURCE_PRECEDENCE_DEVICE_FILE

#: How long before a recording starts an activity may start and still be the same effort: it must be a recording that
#: runs into this one, and a day's activity is never longer than this. It is also the longest an activity a client
#: enters by hand may last.
EFFORT_LOOKBACK = timedelta(days=7)

#: The most characters an activity's description and private notes hold.
MAX_TEXT_LENGTH = 2500

#: The largest whole number an activity's integer columns (distance, elevation gain, calories) hold.
MAX_WHOLE = 2**31 - 1

#: The bound, exclusive, of what an activity's DECIMAL(20, 10) columns (elapsed and timer time, speed, pace) hold: ten
#: digits before the point.
DECIMAL_CEILING = 10**10


def file_source_precedence(extension: str) -> int:
    """Return the precedence of a file source by its extension.

    Args:
        extension: The file's extension with its dot, such as ``.fit``.

    Returns:
        The device-file precedence for a FIT file, the generic-file one for any other format.
    """
    if extension.lower() == ".fit":
        return SOURCE_PRECEDENCE_DEVICE_FILE
    return SOURCE_PRECEDENCE_GENERIC_FILE


#: The English display name of each activity type by stored id.
ACTIVITY_ID_TO_NAME = {activity_type.stored: activity_type.label for activity_type in ActivityType}


# Global Activity Type Mappings (Name to ID) - Case Insensitive Keys
ACTIVITY_NAME_TO_ID = {name.lower(): activity_type_id for activity_type_id, name in ACTIVITY_ID_TO_NAME.items()}

#: Activity types recorded on a virtual platform (Zwift and the like). Any GPS
#: position such a file carries describes the platform's synthetic route rather
#: than where the athlete actually was, so it must not be used to resolve their
#: timezone, and such an activity adds nothing to its owner's heatmap. Named for
#: the question the parsers ask, so every consumer shares one answer.
VIRTUAL_ACTIVITY_TYPES = frozenset({3, 7})

_GEAR = gears_schema.GearType

#: The gear types an activity of each type may use, at most one gear of each. A type absent here takes no gear; a
#: multisport activity's gear is its legs'.
GEAR_TYPES_BY_ACTIVITY_TYPE: dict[ActivityType, frozenset[gears_schema.GearType]] = {
    **dict.fromkeys(
        (
            ActivityType.RUN,
            ActivityType.TRAIL_RUN,
            ActivityType.TRACK_RUN,
            ActivityType.WALK,
            ActivityType.HIKE,
            ActivityType.MOUNTAINEERING,
            ActivityType.SNOW_SHOEING,
        ),
        frozenset({_GEAR.SHOES}),
    ),
    **dict.fromkeys(
        (ActivityType.VIRTUAL_RUN, ActivityType.TREADMILL_RUN, ActivityType.INDOOR_WALK),
        frozenset({_GEAR.SHOES, _GEAR.TREADMILL}),
    ),
    **dict.fromkeys(
        (
            ActivityType.RIDE,
            ActivityType.GRAVEL_RIDE,
            ActivityType.MTB_RIDE,
            ActivityType.COMMUTING_RIDE,
            ActivityType.MIXED_SURFACE_RIDE,
            ActivityType.EBIKE_RIDE,
            ActivityType.EBIKE_MOUNTAIN_RIDE,
        ),
        frozenset({_GEAR.BIKE}),
    ),
    **dict.fromkeys((ActivityType.VIRTUAL_RIDE, ActivityType.INDOOR_RIDE), frozenset({_GEAR.BIKE, _GEAR.BIKE_TRAINER})),
    **dict.fromkeys((ActivityType.LAP_SWIMMING, ActivityType.OPEN_WATER_SWIMMING), frozenset({_GEAR.WETSUIT})),
    **dict.fromkeys(
        (
            ActivityType.TENNIS,
            ActivityType.TABLE_TENNIS,
            ActivityType.BADMINTON,
            ActivityType.SQUASH,
            ActivityType.RACQUETBALL,
            ActivityType.PICKLEBALL,
            ActivityType.PADEL,
        ),
        frozenset({_GEAR.RACQUET}),
    ),
    **dict.fromkeys((ActivityType.ALPINE_SKI, ActivityType.NORDIC_SKI), frozenset({_GEAR.SKI})),
    ActivityType.SNOWBOARD: frozenset({_GEAR.SNOWBOARD}),
    ActivityType.WINDSURF: frozenset({_GEAR.WINDSURF}),
    **dict.fromkeys(
        (ActivityType.STAND_UP_PADDLING, ActivityType.SURF, ActivityType.KITESURF),
        frozenset({_GEAR.WATER_SPORTS_BOARD}),
    ),
}


def activity_types_taking_gear_type(gear_type: gears_schema.GearType) -> frozenset[ActivityType]:
    """Return the activity types that may use a gear type.

    Args:
        gear_type: The gear type.

    Returns:
        The activity types whose gear types include it.
    """
    return frozenset(
        activity_type for activity_type, gear_types in GEAR_TYPES_BY_ACTIVITY_TYPE.items() if gear_type in gear_types
    )


#: How many of the latest likers an activity's social summary names.
MAX_RECENT_LIKERS = 3

#: The most gear one activity can carry: one of each gear type its type may use.
MAX_GEARS_PER_ACTIVITY = max(len(gear_types) for gear_types in GEAR_TYPES_BY_ACTIVITY_TYPE.values())

#: The sport each activity type belongs to. The activities module owns the
#: activity-type vocabulary, so it owns the grouping over it too: a consumer that
#: needs "which types count as running?" asks here instead of keeping its own
#: copy of the ids. ``modules.users.users_goals`` had one, and the two agreed on
#: running, cycling and swimming while quietly disagreeing about walking — the
#: kind of divergence that shows up as an activity counting towards a sport's
#: totals but not towards a goal for the same sport.
#:
#: Keys match the per-sport attribute names on
#: :class:`~modules.activities.activity.schema.ActivityStatsRead`.
ACTIVITY_TYPES_BY_SPORT: dict[str, tuple[int, ...]] = {
    "run": (1, 2, 3, 34, 40),
    "bike": (4, 5, 6, 7, 27, 28, 29, 35, 36),
    "swim": (8, 9),
    "walk": (11, 31),
    "hike": (12, 52),
    "rowing": (13,),
    "snow_ski": (15, 16),
    "snowboard": (17,),
    "windsurf": (30,),
    "stand_up_paddling": (32,),
    "surf": (33,),
    "kayaking": (42,),
    "sailing": (43,),
    "snow_shoeing": (44,),
    "inline_skating": (45,),
    "climbing": (49, 50, 51),
    "kitesurf": (53,),
}

#: ``ACTIVITY_TYPES_BY_SPORT`` reversed: the sport of each activity type that has one,
#: so a lookup is a dict access rather than a scan of every sport's ids.
SPORT_BY_ACTIVITY_TYPE: dict[int, str] = {
    activity_type: sport
    for sport, activity_types in ACTIVITY_TYPES_BY_SPORT.items()
    for activity_type in activity_types
}


def sports_compatible(activity_type_a: int, activity_type_b: int) -> bool:
    """Return whether two activity types can be recordings of one effort.

    The same type, two types of one sport, or a multisport activity with any type: a multisport recording covers
    the sports of its legs. A type that belongs to no sport matches only itself.

    Args:
        activity_type_a: The stored id of the first type.
        activity_type_b: The stored id of the second type.

    Returns:
        ``True`` when the types are compatible.
    """
    if activity_type_a == activity_type_b or ActivityType.MULTISPORT.stored in (activity_type_a, activity_type_b):
        return True
    return any(activity_type_a in types and activity_type_b in types for types in ACTIVITY_TYPES_BY_SPORT.values())


#: The activity types on foot, whose cadence is stored in steps per minute (spm) while their sources report one
#: leg's rate (rpm): running, walking, hiking and snowshoeing. Mirrors the frontend ``RUNNING_TYPES`` and
#: ``WALKING_TYPES`` sets (``activityType.ts``).
STEP_CADENCE_TYPE_IDS = frozenset(
    ACTIVITY_TYPES_BY_SPORT["run"]
    + ACTIVITY_TYPES_BY_SPORT["walk"]
    + ACTIVITY_TYPES_BY_SPORT["hike"]
    + ACTIVITY_TYPES_BY_SPORT["snow_shoeing"]
)


def is_step_cadence_type(activity_type_id: int | None) -> bool:
    """Return whether an activity type's cadence is stored in steps per minute.

    Args:
        activity_type_id: Numeric activity type, or ``None``.

    Returns:
        ``True`` for the types on foot: running, walking, hiking and snowshoeing.
    """
    return activity_type_id in STEP_CADENCE_TYPE_IDS


class RecordType(StoredStrEnum):
    """A record; ``stored`` is its place in the catalogue, stable once released and never reused.

    The numbers leave room to add records to a sport.
    """

    RUN_400M = ("run_400m", 1)
    RUN_1K = ("run_1k", 2)
    RUN_1MILE = ("run_1mile", 3)
    RUN_5K = ("run_5k", 4)
    RUN_10K = ("run_10k", 5)
    RUN_15K = ("run_15k", 6)
    RUN_10MILE = ("run_10mile", 7)
    RUN_HALF_MARATHON = ("run_half_marathon", 8)
    RUN_30K = ("run_30k", 9)
    RUN_MARATHON = ("run_marathon", 10)
    RUN_50K = ("run_50k", 11)
    RUN_LONGEST = ("run_longest", 12)
    BIKE_10K = ("bike_10k", 20)
    BIKE_20K = ("bike_20k", 21)
    BIKE_40K = ("bike_40k", 22)
    BIKE_100K = ("bike_100k", 23)
    BIKE_LONGEST = ("bike_longest", 24)
    BIKE_MOST_ELEVATION = ("bike_most_elevation", 25)
    BIKE_POWER_5S = ("bike_power_5s", 26)
    BIKE_POWER_1MIN = ("bike_power_1min", 27)
    BIKE_POWER_5MIN = ("bike_power_5min", 28)
    BIKE_POWER_20MIN = ("bike_power_20min", 29)
    BIKE_POWER_60MIN = ("bike_power_60min", 30)
    SWIM_POOL_LONGEST = ("swim_pool_longest", 40)
    SWIM_OPEN_WATER_LONGEST = ("swim_open_water_longest", 41)


class FeedScope(StrEnum):
    """Whose activities the cursor feed lists.

    Attributes:
        FOLLOWING: The activities of the users the caller follows, as the caller may see them.
        MINE: The caller's own activities, of every visibility.
    """

    FOLLOWING = "following"
    MINE = "mine"


class HeatmapScope(StrEnum):
    """Whose activities a heatmap adds up.

    Attributes:
        MINE: The caller's own activities.
        VISIBLE: The caller's own activities and every other user's whose map the caller may see.
    """

    MINE = "mine"
    VISIBLE = "visible"


class StatsPeriod(StrEnum):
    """The periods the per-sport stats cover.

    Attributes:
        WEEK: The current week.
        MONTH: The current month.
    """

    WEEK = "week"
    MONTH = "month"


class SummaryPeriod(StrEnum):
    """The periods an activity summary covers.

    Attributes:
        WEEK: One week, by day.
        MONTH: One month, by week.
        YEAR: One year, by month.
        LIFETIME: Every activity, by year.
    """

    WEEK = "week"
    MONTH = "month"
    YEAR = "year"
    LIFETIME = "lifetime"


#: The ``ActivityEdit`` fields that state what was measured. A recording owns them, so only an activity the athlete
#: entered by hand, whose every source is manual, accepts them.
MANUAL_MEASURED_FIELDS = frozenset({"distance", "start_time", "duration_seconds", "elevation_gain", "calories"})

#: The athlete's own ratings of a session. A file only fills them (a reprocess keeps the stored value), and only the
#: owner sees them.
ATHLETE_RATING_FIELDS = ("workout_rpe", "workout_feeling")

#: The activity fields that decide who may see an activity or a part of it. A multisport activity owns them for
#: its legs.
PRIVACY_FIELDS = frozenset(
    {
        "visibility",
        "is_hidden",
        "hide_start_time",
        "hide_location",
        "hide_map",
        "hide_hr",
        "hide_calories",
        "hide_power",
        "hide_cadence",
        "hide_elevation",
        "hide_speed",
        "hide_pace",
        "hide_laps",
        "hide_workout_sets_steps",
        "hide_gear",
        "hide_photos",
    }
)

#: The activity columns that say which stretch of its recording the activity is made of. Writing one of them narrows
#: every sample the activity reads, and so its route: derived state drawn from that route (a map thumbnail, a heatmap
#: track) has to be re-derived, and a subscriber of ``activity.updated`` decides whether an update moved one.
ROUTE_BOUND_FIELDS = frozenset({"trim_start_ms", "trim_end_ms"})
#: The activity columns a file analysis computes, which a reprocess rewrites; the start point is derived from the
#: samples. Everything else is the owner's (``ActivityEdit``), a provider's (ids), geocoding's (city, town, country) or
#: fixed at import (start time, owner).
DERIVED_FIELDS = (
    "distance",
    "end_time",
    "timezone",
    "total_elapsed_time",
    "total_timer_time",
    "elevation_gain",
    "elevation_loss",
    "pace",
    "average_speed",
    "max_speed",
    "average_power",
    "max_power",
    "normalized_power",
    "average_hr",
    "max_hr",
    "average_cad",
    "max_cad",
    "calories",
    "tracker_manufacturer",
    "tracker_model",
    "heart_rate_source",
    "total_cycles",
    "pool_length",
    "pool_length_unit",
    "length_count",
    "swim_stroke",
    "start_latitude",
    "start_longitude",
)

#: The derived columns that sum up the pool lengths of a lap swim.
POOL_SWIM_FIELDS = ("pool_length", "pool_length_unit", "length_count", "swim_stroke")

#: The earliest year a yearly summary may be requested for.
MIN_SUMMARY_YEAR = 1900

#: The sport bucket of an activity type that belongs to no sport in :data:`ACTIVITY_TYPES_BY_SPORT`.
OTHER_SPORT = "other"


class ActivitySortField(StrEnum):
    """Sort keys the activity list endpoints accept, in the order they appear in the UI.

    A real enum so FastAPI validates the query parameter and publishes the accepted values.
    """

    type = "type"
    name = "name"
    location = "location"
    start_time = "start_time"
    duration = "duration"
    distance = "distance"
    pace = "pace"
    calories = "calories"
    elevation = "elevation"
    average_hr = "average_hr"


#: The activity columns each sort key orders by (highest precedence first). One declaration
#: feeds both the transport validator and the query's ``SORT_MAP``, so a key the endpoint
#: accepts always has an ordering.
#:
#: Column *names* rather than ORM attributes: a contract-layer constant must not
#: import the persistence layer. ``crud`` resolves them against the model.
ACTIVITY_SORT_FIELDS: dict[ActivitySortField, tuple[str, ...]] = {
    ActivitySortField.type: ("activity_type",),
    ActivitySortField.name: ("name",),
    ActivitySortField.location: ("country", "city", "town"),
    ActivitySortField.start_time: ("start_time",),
    ActivitySortField.duration: ("total_timer_time",),
    ActivitySortField.distance: ("distance",),
    ActivitySortField.pace: ("pace",),
    ActivitySortField.calories: ("calories",),
    ActivitySortField.elevation: ("elevation_gain",),
    ActivitySortField.average_hr: ("average_hr",),
}

#: The sort key applied when a request names none.
DEFAULT_ACTIVITY_SORT_FIELD = ActivitySortField.start_time


class ActivitySortOrder(StrEnum):
    """Accepted sort directions.

    Attributes:
        ASC: Ascending.
        DESC: Descending.
    """

    ASC = "asc"
    DESC = "desc"


# Add specific variations found in define_activity_type
ACTIVITY_NAME_TO_ID.update(
    {
        "running": 1,
        "trail running": 2,
        "trail_running": 2,
        "trailrun": 2,
        "trail": 2,
        "virtualrun": 3,
        "virtual_run": 3,
        "cycling": 4,
        "biking": 4,
        "road": 4,
        "road_biking": 4,
        "cyclocross": 4,
        "gravelride": 5,
        "gravel_cycling": 5,
        "mountainbikeride": 6,
        "mountain": 6,
        "mountain_biking": 6,
        "virtualride": 7,
        "virtual_ride": 7,
        "swim": 8,
        "swimming": 8,
        "lap_swimming": 8,
        "open_water_swimming": 9,
        "open_water": 9,
        "walk": 11,
        "walking": 11,
        "casual_walking": 11,
        "hike": 12,
        "hiking": 12,
        "rowing": 13,
        "indoor_rowing": 13,
        "yoga": 14,
        "alpineski": 15,
        "resort_skiing": 15,
        "alpine_skiing": 15,
        "nordicski": 16,
        "cross_country_skiing": 16,
        "skate_skiing": 16,
        "snowboard": 17,
        "snowboarding": 17,
        "transition": 18,
        "transition_v2": 18,
        "strength_training": 19,
        "weighttraining": 19,
        "crossfit": 20,
        "tennis": 21,
        "tabletennis": 22,
        "table_tennis": 22,
        "badminton": 23,
        "squash": 24,
        "racquetball": 25,
        "pickleball": 26,
        "commuting_ride": 27,
        "indoor_ride": 28,
        "indoor_cycling": 28,
        "mixed_surface_ride": 29,
        "windsurf": 30,
        "windsurfing": 30,
        "indoor_walking": 31,
        "stand_up_paddleboarding": 32,
        "standuppaddling": 32,
        "surfing": 33,
        "track running": 34,
        "trackrun": 34,
        "track": 34,
        "ebikeride": 35,
        "e_bike": 35,
        "e_biking": 35,
        "ebike": 35,
        "e_bike_ride": 35,
        "e_bike_fitness": 35,
        "emountainbikeride": 36,
        "e_bike_mountain": 36,
        "ebikemountain": 36,
        "e_bike_mountain_ride": 36,
        "ebikemountainride": 36,
        "iceskate": 37,
        "ice_skating": 37,
        "soccer": 38,
        "padel": 39,
        "padelball": 39,
        "paddelball": 39,
        "treadmill": 40,
        "treadmill_running": 40,
        "indoor_running": 40,
        "cardio_training": 41,
        "indoor_cardio": 41,
        "kayaking": 42,
        "sailing": 43,
        "sail": 43,
        "snowshoeing": 44,
        "snowshoe": 44,
        "inline_skating": 45,
        "inlineskate": 45,
        "hiit": 46,
        "high_intensity_interval_training": 46,
        "highintensityintervaltraining": 46,
        "jump_rope": 47,
        "jumprope": 47,
        "multi_sport": 48,
        "rock_climbing": 49,
        "rockclimbing": 49,
        "rockclimb": 49,
        "indoor_climbing": 50,
        "kitesurfing": 53,
        "kiteboarding": 53,
    }
)


def define_activity_type(activity_type_name: str) -> int:
    """Map an activity-type name to its id (case-insensitive).

    Args:
        activity_type_name: The provider/parser sport-type name.

    Returns:
        The matching activity-type id, or ``10`` (Workout) when the name is not
        recognised or is not a string.
    """
    default_type_id = 10

    if isinstance(activity_type_name, str):
        return ACTIVITY_NAME_TO_ID.get(activity_type_name.lower(), default_type_id)
    return default_type_id


def set_activity_name_based_on_activity_type(activity_type_id: int) -> str:
    """Map an activity-type id to a display name.

    Args:
        activity_type_id: The activity-type id.

    Returns:
        The mapped name; unknown ids and ``10`` yield ``"Workout"``, every other
        type gets a ``" workout"`` suffix (e.g. ``"Run workout"``).
    """
    mapping = ACTIVITY_ID_TO_NAME.get(activity_type_id, "Workout")

    return mapping + " workout" if mapping != "Workout" else mapping
