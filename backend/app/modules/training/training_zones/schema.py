"""Pydantic request and response shapes for training zones."""

import datetime
import itertools
import uuid
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

import core.pagination as core_pagination
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_zones.constants as training_zones_constants

_EDGES_DESCRIPTION = (
    f"Zone edges in whole percent of the method's anchor, {training_zones_constants.MIN_EDGES} to "
    f"{training_zones_constants.MAX_EDGES} of them: strictly increasing, or strictly decreasing for a pace method"
)

#: The widest bound any method allows; ``check_zone_set`` applies the method's own.
_EDGE = Annotated[
    StrictInt,
    Field(
        ge=min(lowest for lowest, _ in training_zones_constants.EDGE_BOUNDS.values()),
        le=max(highest for _, highest in training_zones_constants.EDGE_BOUNDS.values()),
        description="One zone edge in whole percent of the method's anchor",
    ),
]


def check_zone_set(
    kind: training_zones_constants.ZoneKind,
    sport: training_thresholds_constants.TrainingSport | None,
    method: training_zones_constants.ZoneMethod,
    edges: list[int] | tuple[int, ...],
) -> None:
    """Refuse a set of zones that does not fit its kind, sport or method.

    Args:
        kind: What the zones divide.
        sport: The sport the set is for, or ``None`` for all sports.
        method: How the edges are read.
        edges: The edges, in whole percent of the method's anchor.

    Raises:
        ValueError: If the method is not of the kind, the sport is not allowed for the method, the number of edges
            or an edge is out of bounds, or the edges do not strictly increase (strictly decrease for a pace
            method).
    """
    if method not in training_zones_constants.METHODS_BY_KIND[kind]:
        raise ValueError(f"{method} is not a {kind} method")
    if sport not in training_zones_constants.ALLOWED_SPORTS_BY_METHOD[method]:
        raise ValueError(f"{method} cannot be set for {sport or 'all sports'}")
    if not training_zones_constants.MIN_EDGES <= len(edges) <= training_zones_constants.MAX_EDGES:
        raise ValueError(
            f"A set has between {training_zones_constants.MIN_EDGES} and {training_zones_constants.MAX_EDGES} edges"
        )
    lowest, highest = training_zones_constants.EDGE_BOUNDS[method]
    if any(not lowest <= edge <= highest for edge in edges):
        raise ValueError(f"Every {method} edge must be between {lowest} and {highest}")
    pairs = list(itertools.pairwise(edges))
    if method in training_zones_constants.DESCENDING_METHODS:
        if any(after >= before for before, after in pairs):
            raise ValueError(f"{method} edges must strictly decrease")
    elif any(after <= before for before, after in pairs):
        raise ValueError(f"{method} edges must strictly increase")


class TrainingZoneSetCreate(BaseModel):
    """A set of zones a client saves for one kind and sport.

    Attributes:
        kind: What the zones divide.
        sport: The sport the set is for, or ``None`` for all sports.
        method: How the edges are read.
        edges_percent: The edges, in whole percent of the method's anchor.
    """

    kind: training_zones_constants.ZoneKind = Field(..., description="What the zones divide")
    sport: training_thresholds_constants.TrainingSport | None = Field(
        default=None, description="Sport the set is for; null for all sports"
    )
    method: training_zones_constants.ZoneMethod = Field(..., description="How the edges are read")
    edges_percent: list[_EDGE] = Field(
        ...,
        min_length=training_zones_constants.MIN_EDGES,
        max_length=training_zones_constants.MAX_EDGES,
        description=_EDGES_DESCRIPTION,
    )

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _check_set(self) -> Self:
        """Apply the kind, sport and edge rules.

        Returns:
            The validated set.

        Raises:
            ValueError: If the set does not fit its kind, sport or method.
        """
        check_zone_set(self.kind, self.sport, self.method, self.edges_percent)
        return self


class TrainingZoneSetReplace(BaseModel):
    """The body of a PUT: the method and edges of a stored set.

    The kind and the sport cannot change, because that is a different set: a client deletes the set and saves a
    new one. The rules depend on the stored kind and sport, so the service checks them.

    Attributes:
        method: How the edges are read.
        edges_percent: The edges, in whole percent of the method's anchor.
    """

    method: training_zones_constants.ZoneMethod = Field(..., description="How the edges are read")
    edges_percent: list[_EDGE] = Field(
        ...,
        min_length=training_zones_constants.MIN_EDGES,
        max_length=training_zones_constants.MAX_EDGES,
        description=_EDGES_DESCRIPTION,
    )

    model_config = ConfigDict(extra="forbid")


class TrainingZoneSetRead(BaseModel):
    """A saved set of zones.

    Attributes:
        id: Unique identifier of the set.
        user_id: Its owner.
        kind: What the zones divide.
        sport: The sport the set is for, or ``None`` for all sports.
        method: How the edges are read.
        edges_percent: The edges, in whole percent of the method's anchor.
        version: Optimistic-concurrency counter, also sent as the ETag.
    """

    id: uuid.UUID = Field(..., description="Unique identifier of the zone set")
    user_id: uuid.UUID = Field(..., description="The set's owner")
    kind: training_zones_constants.ZoneKind = Field(..., description="What the zones divide")
    sport: training_thresholds_constants.TrainingSport | None = Field(
        default=None, description="Sport the set is for; null for all sports"
    )
    method: training_zones_constants.ZoneMethod = Field(..., description="How the edges are read")
    edges_percent: list[StrictInt] = Field(
        ..., max_length=training_zones_constants.MAX_EDGES, description=_EDGES_DESCRIPTION
    )
    version: StrictInt = Field(default=1, ge=1, description="Optimistic-concurrency counter, also sent as the ETag")

    model_config = ConfigDict(from_attributes=True, extra="forbid")


#: One page of a user's zone sets.
TrainingZoneSetPage = core_pagination.Page[TrainingZoneSetRead]


class EffectiveZonesRead(BaseModel):
    """The zones in force for one kind.

    Attributes:
        method: How the edges are read.
        edges_percent: The edges, in whole percent of the method's anchor.
        is_default: Whether the athlete set nothing and the default applies.
        zone_set_id: The saved set in force, or ``None`` for a default.
        edges: The edges in bpm, watts or metres per second, ascending, or ``None`` when an anchor is unknown.
    """

    method: training_zones_constants.ZoneMethod = Field(..., description="How the edges are read")
    edges_percent: list[StrictInt] = Field(..., description=_EDGES_DESCRIPTION)
    is_default: bool = Field(..., description="Whether the default applies because the athlete set nothing")
    zone_set_id: uuid.UUID | None = Field(
        default=None, description="Identifier of the saved set in force; null for a default"
    )
    edges: list[float] | None = Field(
        default=None,
        description=(
            "Edges between neighbouring zones, ascending: bpm for heart rate, watts for power, metres per second "
            "for pace; null when a threshold the method needs is unknown on the date"
        ),
    )

    model_config = ConfigDict(extra="forbid")


class TrainingZonesEffectiveRead(BaseModel):
    """Every kind of zones in force for a user on a date and sport.

    Attributes:
        date: The date the zones are in force on.
        sport: The sport asked for, or ``None`` for all sports.
        heart_rate: The heart-rate zones, or ``None`` when no setting and no default applies.
        power: The power zones, or ``None`` when no setting and no default applies.
        pace: The pace zones, or ``None`` when no setting and no default applies.
    """

    date: datetime.date = Field(..., description="Local date the zones are in force on")
    sport: training_thresholds_constants.TrainingSport | None = Field(
        default=None, description="Sport asked for; null for all sports"
    )
    heart_rate: EffectiveZonesRead | None = Field(default=None, description="Heart-rate zones; edges in bpm")
    power: EffectiveZonesRead | None = Field(default=None, description="Power zones; edges in watts")
    pace: EffectiveZonesRead | None = Field(default=None, description="Pace zones; edges in metres per second")

    model_config = ConfigDict(extra="forbid")
