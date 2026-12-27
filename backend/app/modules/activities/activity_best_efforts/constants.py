"""The catalogue of records: what each one measures, which activities count for it and what is believed."""

from dataclasses import dataclass
from enum import StrEnum

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_streams.constants as activity_streams_constants
from core.stored_enum import StoredStrEnum

#: How many places a record has.
RECORD_PLACES = 3


class RecordSport(StrEnum):
    """A sport that has records; the value is its key in ``ACTIVITY_TYPES_BY_SPORT``."""

    RUN = "run"
    BIKE = "bike"
    SWIM = "swim"


class RecordKind(StrEnum):
    """What a record ranks.

    Attributes:
        FASTEST_DISTANCE: The fewest elapsed seconds over a distance, from the samples.
        BEST_POWER: The highest mean power over a window, from the samples.
        LONGEST_DISTANCE: The longest distance of a whole activity.
        MOST_ELEVATION: The largest elevation gain of a whole activity.
    """

    FASTEST_DISTANCE = "fastest_distance"
    BEST_POWER = "best_power"
    LONGEST_DISTANCE = "longest_distance"
    MOST_ELEVATION = "most_elevation"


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


#: The parent activity's flags that withhold a record of each kind from others. A time over a distance is a pace.
HIDE_FLAGS_BY_KIND: dict[RecordKind, tuple[str, ...]] = {
    RecordKind.FASTEST_DISTANCE: ("hide_speed", "hide_pace"),
    RecordKind.BEST_POWER: ("hide_power",),
    RecordKind.LONGEST_DISTANCE: (),
    RecordKind.MOST_ELEVATION: ("hide_elevation",),
}

#: The value of the activity each record of a whole activity ranks.
MEASURE_BY_KIND: dict[RecordKind, activity_contracts.RecordMeasure] = {
    RecordKind.LONGEST_DISTANCE: activity_contracts.RecordMeasure.DISTANCE,
    RecordKind.MOST_ELEVATION: activity_contracts.RecordMeasure.ELEVATION_GAIN,
}


@dataclass(frozen=True, slots=True)
class RecordSpec:
    """What one record measures and which activities count for it.

    Attributes:
        record_type: The record.
        sport: The sport it is a record of.
        kind: What it ranks.
        effort: The stored effort it reads; ``None`` for a record of a whole activity.
        target: The metres of a fastest distance or the seconds of a power window; ``None`` otherwise.
        qualifying_types: The activity types it counts. A multisport activity is none of them: its legs count.
        ceiling: The highest mean speed in m/s or mean power in watts that is believed; ``None`` for a record of a
            whole activity.
    """

    record_type: RecordType
    sport: RecordSport
    kind: RecordKind
    effort: activity_streams_constants.EffortKind | None
    target: float | None
    qualifying_types: frozenset[activity_constants.ActivityType]
    ceiling: float | None

    @property
    def believable_value(self) -> float | None:
        """Return the best stored value that is believed.

        Returns:
            The fewest seconds of a distance, the most watts of a power window, or ``None`` for a record that reads
            no effort.
        """
        if self.ceiling is None or self.target is None:
            return None
        return self.target / self.ceiling if self.kind is RecordKind.FASTEST_DISTANCE else self.ceiling


_Type = activity_constants.ActivityType

# A time over a distance counts only where the distance is measured: not on a treadmill, a trainer or in a virtual
# world. An e-bike's motor makes its efforts incomparable, so no record counts it.
_RUN_DISTANCE_TYPES = frozenset({_Type.RUN, _Type.TRAIL_RUN, _Type.TRACK_RUN})
_RUN_TYPES = frozenset(_Type.from_stored(stored) for stored in activity_constants.ACTIVITY_TYPES_BY_SPORT["run"])
_BIKE_DISTANCE_TYPES = frozenset(
    {_Type.RIDE, _Type.GRAVEL_RIDE, _Type.MTB_RIDE, _Type.COMMUTING_RIDE, _Type.MIXED_SURFACE_RIDE}
)
# Power is measured as well indoors as out.
_BIKE_POWER_TYPES = _BIKE_DISTANCE_TYPES | {_Type.VIRTUAL_RIDE, _Type.INDOOR_RIDE}

# The ceilings leave out what is not an effort of the sport: a GPS jump, or a drive or a ride recorded as a run. A run
# ceiling is about 10% above the pace of the men's world record of the distance, a little more over 400 m, which leaves
# room for GPS error and a downhill course; 15 km, 10 miles, 30 km and 50 km take that of the next shorter distance
# with a record. Downhills and drafting would make a tighter bike ceiling drop real efforts.
_BIKE_CEILING_MPS = 25.0
_POWER_CEILING_WATTS = 2500.0


def _fastest(
    record_type: RecordType,
    sport: RecordSport,
    effort: activity_streams_constants.EffortKind,
    types: frozenset[activity_constants.ActivityType],
    ceiling: float,
) -> RecordSpec:
    """Describe the record of the fastest time over a distance.

    Args:
        record_type: The record.
        sport: Its sport.
        effort: The stored distance it reads, whose length is its target.
        types: The activity types it counts.
        ceiling: The highest believable mean speed in m/s.

    Returns:
        The record.
    """
    target = activity_streams_constants.EFFORT_DISTANCE_METERS[effort]
    return RecordSpec(record_type, sport, RecordKind.FASTEST_DISTANCE, effort, target, types, ceiling)


def _power(record_type: RecordType, effort: activity_streams_constants.EffortKind) -> RecordSpec:
    """Describe the record of the highest mean power over a window.

    Args:
        record_type: The record.
        effort: The stored window it reads, whose length is its target.

    Returns:
        The record.
    """
    target = activity_streams_constants.EFFORT_POWER_SECONDS[effort]
    return RecordSpec(
        record_type, RecordSport.BIKE, RecordKind.BEST_POWER, effort, target, _BIKE_POWER_TYPES, _POWER_CEILING_WATTS
    )


def _whole_activity(
    record_type: RecordType,
    sport: RecordSport,
    kind: RecordKind,
    types: frozenset[activity_constants.ActivityType],
) -> RecordSpec:
    """Describe a record of a value of a whole activity.

    Args:
        record_type: The record.
        sport: Its sport.
        kind: Which value it ranks.
        types: The activity types it counts.

    Returns:
        The record.
    """
    return RecordSpec(record_type, sport, kind, None, None, types, None)


_Effort = activity_streams_constants.EffortKind
_RUN = RecordSport.RUN
_BIKE = RecordSport.BIKE
_SWIM = RecordSport.SWIM
_LONGEST = RecordKind.LONGEST_DISTANCE

#: Every record, in catalogue order.
RECORD_SPECS: dict[RecordType, RecordSpec] = {
    spec.record_type: spec
    for spec in (
        _fastest(RecordType.RUN_400M, _RUN, _Effort.DISTANCE_400M, _RUN_DISTANCE_TYPES, 10.5),
        _fastest(RecordType.RUN_1K, _RUN, _Effort.DISTANCE_1K, _RUN_DISTANCE_TYPES, 8.4),
        _fastest(RecordType.RUN_1MILE, _RUN, _Effort.DISTANCE_1MILE, _RUN_DISTANCE_TYPES, 8.0),
        _fastest(RecordType.RUN_5K, _RUN, _Effort.DISTANCE_5K, _RUN_DISTANCE_TYPES, 7.3),
        _fastest(RecordType.RUN_10K, _RUN, _Effort.DISTANCE_10K, _RUN_DISTANCE_TYPES, 7.0),
        _fastest(RecordType.RUN_15K, _RUN, _Effort.DISTANCE_15K, _RUN_DISTANCE_TYPES, 7.0),
        _fastest(RecordType.RUN_10MILE, _RUN, _Effort.DISTANCE_10MILE, _RUN_DISTANCE_TYPES, 7.0),
        _fastest(RecordType.RUN_HALF_MARATHON, _RUN, _Effort.DISTANCE_HALF_MARATHON, _RUN_DISTANCE_TYPES, 6.8),
        _fastest(RecordType.RUN_30K, _RUN, _Effort.DISTANCE_30K, _RUN_DISTANCE_TYPES, 6.8),
        _fastest(RecordType.RUN_MARATHON, _RUN, _Effort.DISTANCE_MARATHON, _RUN_DISTANCE_TYPES, 6.5),
        _fastest(RecordType.RUN_50K, _RUN, _Effort.DISTANCE_50K, _RUN_DISTANCE_TYPES, 6.5),
        _whole_activity(RecordType.RUN_LONGEST, _RUN, _LONGEST, _RUN_TYPES),
        _fastest(RecordType.BIKE_10K, _BIKE, _Effort.DISTANCE_10K, _BIKE_DISTANCE_TYPES, _BIKE_CEILING_MPS),
        _fastest(RecordType.BIKE_20K, _BIKE, _Effort.DISTANCE_20K, _BIKE_DISTANCE_TYPES, _BIKE_CEILING_MPS),
        _fastest(RecordType.BIKE_40K, _BIKE, _Effort.DISTANCE_40K, _BIKE_DISTANCE_TYPES, _BIKE_CEILING_MPS),
        _fastest(RecordType.BIKE_100K, _BIKE, _Effort.DISTANCE_100K, _BIKE_DISTANCE_TYPES, _BIKE_CEILING_MPS),
        _whole_activity(RecordType.BIKE_LONGEST, _BIKE, _LONGEST, _BIKE_DISTANCE_TYPES),
        _whole_activity(RecordType.BIKE_MOST_ELEVATION, _BIKE, RecordKind.MOST_ELEVATION, _BIKE_DISTANCE_TYPES),
        _power(RecordType.BIKE_POWER_5S, _Effort.POWER_5S),
        _power(RecordType.BIKE_POWER_1MIN, _Effort.POWER_1MIN),
        _power(RecordType.BIKE_POWER_5MIN, _Effort.POWER_5MIN),
        _power(RecordType.BIKE_POWER_20MIN, _Effort.POWER_20MIN),
        _power(RecordType.BIKE_POWER_60MIN, _Effort.POWER_60MIN),
        _whole_activity(RecordType.SWIM_POOL_LONGEST, _SWIM, _LONGEST, frozenset({_Type.LAP_SWIMMING})),
        _whole_activity(RecordType.SWIM_OPEN_WATER_LONGEST, _SWIM, _LONGEST, frozenset({_Type.OPEN_WATER_SWIMMING})),
    )
}
