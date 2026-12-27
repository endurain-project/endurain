"""Turning stored efforts and activity values into what a viewer is answered.

Nothing is masked here: the rows of an activity's own page are masked by the child collection they are served through,
and the query of the reads across a user's activities leaves out what the viewer may not learn.
"""

import uuid
from datetime import datetime
from typing import Any

import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_best_efforts.constants as activity_best_efforts_constants
import modules.activities.activity_best_efforts.schema as activity_best_efforts_schema
import modules.activities.activity_streams.contracts as activity_streams_contracts

_Kind = activity_best_efforts_constants.RecordKind


def _measured(spec: activity_best_efforts_constants.RecordSpec, value: float) -> dict[str, Any]:
    """Return the fields a record of some kind fills from a value.

    Args:
        spec: The record.
        value: The seconds, watts or meters ranked.

    Returns:
        The fields by name.
    """
    match spec.kind:
        case _Kind.FASTEST_DISTANCE:
            return {"elapsed_seconds": value, "distance_meters": spec.target}
        case _Kind.BEST_POWER:
            return {"average_power_watts": value, "duration_seconds": spec.target}
        case _Kind.LONGEST_DISTANCE:
            return {"distance_meters": value}
        case _Kind.MOST_ELEVATION:
            return {"elevation_gain_meters": value}


def _seconds(milliseconds: int | None) -> float | None:
    """Return milliseconds as seconds, ``None`` as it is."""
    return None if milliseconds is None else milliseconds / 1000


def to_effort_read(
    spec: activity_best_efforts_constants.RecordSpec,
    effort: activity_streams_contracts.ActivityBestEffort | activity_contracts.RecordActivity,
) -> activity_best_efforts_schema.BestEffortRead:
    """Return an effort as a read across a user's activities answers it.

    Args:
        spec: The record.
        effort: The stored effort, or the activity whose value the record ranks.

    Returns:
        The effort, with the start and zone the viewer may learn.
    """
    return activity_best_efforts_schema.BestEffortRead(
        record_type=spec.record_type,
        activity_id=effort.activity_id,
        activity_start_at=effort.visible_start,
        timezone=effort.timezone,
        **_measured(spec, effort.value),
    )


def to_activity_effort_read(
    spec: activity_best_efforts_constants.RecordSpec,
    value: float,
    *,
    activity_id: uuid.UUID,
    start_time: datetime | None,
    timezone: str | None,
    rank_when_set: int | None,
    start_offset_ms: int | None = None,
    end_offset_ms: int | None = None,
) -> activity_best_efforts_schema.ActivityBestEffortRead:
    """Return a row of an activity's own page, before the activity's flags are applied to it.

    Args:
        spec: The record.
        value: The seconds, watts or meters ranked.
        activity_id: The activity.
        start_time: The activity's start as it was read for the viewer.
        timezone: The activity's zone as it was read for the viewer.
        rank_when_set: The place the effort took, or ``None``.
        start_offset_ms: Where the effort starts, or ``None`` for a record of the whole activity.
        end_offset_ms: Where it ends, or ``None`` for a record of the whole activity.

    Returns:
        The row.
    """
    return activity_best_efforts_schema.ActivityBestEffortRead(
        record_type=spec.record_type,
        activity_id=activity_id,
        activity_start_at=start_time,
        timezone=timezone,
        rank_when_set=rank_when_set,
        start_offset_seconds=_seconds(start_offset_ms),
        end_offset_seconds=_seconds(end_offset_ms),
        **_measured(spec, value),
    )


def to_embedded_record(
    spec: activity_best_efforts_constants.RecordSpec,
    value: float,
    activity_id: uuid.UUID,
    place: int,
    *,
    section_ms: tuple[int, int] | None,
    thumbnail_position: tuple[float, float] | None,
) -> activity_schema.ActivityRecordEmbedded:
    """Return a place an activity took in a record, as an activity read embeds it.

    Args:
        spec: The record.
        value: The seconds, watts or meters ranked.
        activity_id: The activity that took it.
        place: The place.
        section_ms: Where the effort starts and ends in the activity, or ``None`` for a record of the whole activity.
        thumbnail_position: Where the effort ends on the thumbnail, or ``None`` when it is not on one.

    Returns:
        The embedded record.
    """
    start_ms, end_ms = section_ms or (None, None)
    return activity_schema.ActivityRecordEmbedded(
        record_type=spec.record_type,
        activity_id=activity_id,
        rank_when_set=place,
        start_offset_seconds=_seconds(start_ms),
        end_offset_seconds=_seconds(end_ms),
        thumbnail_position=(
            None
            if thumbnail_position is None
            else activity_schema.ThumbnailPosition(x=thumbnail_position[0], y=thumbnail_position[1])
        ),
        **_measured(spec, value),
    )
