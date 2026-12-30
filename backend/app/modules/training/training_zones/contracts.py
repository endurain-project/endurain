"""Typed seams of the training zones module, for other modules. Never serialized."""

from dataclasses import dataclass

import modules.training.training_zones.constants as training_zones_constants


@dataclass(frozen=True, kw_only=True)
class ZoneScale:
    """The zones in force for one kind, as absolute edges.

    Attributes:
        method: How the athlete's edges were read.
        edges: The edges between neighbouring zones, ascending, in the channel's unit: bpm for heart rate, watts
            for power and metres per second for pace.
    """

    method: training_zones_constants.ZoneMethod
    edges: tuple[float, ...]


@dataclass(frozen=True, kw_only=True)
class ZonesInForce:
    """The zones in force for an athlete, a sport and a day.

    Attributes:
        heart_rate: The heart-rate zones, in bpm, or ``None`` when there are none.
        power: The power zones, in watts, or ``None`` when there are none.
        pace: The pace zones, in metres per second, or ``None`` when there are none.
    """

    heart_rate: ZoneScale | None
    power: ZoneScale | None
    pace: ZoneScale | None
