"""ORM↔schema transformation for activity lengths.

``crud`` calls these at its edges so ORM rows never leave the persistence layer.
"""

import uuid

import modules.activities.activity_lengths.contracts as activity_lengths_contracts
import modules.activities.activity_lengths.models as activity_lengths_models
import modules.activities.activity_lengths.schema as activity_lengths_schema


def to_read_schema(orm_length: activity_lengths_models.ActivityLengths) -> activity_lengths_schema.ActivityLengthsRead:
    """Convert an ORM row to its read schema.

    Args:
        orm_length: The ORM row to convert.

    Returns:
        The read schema.
    """
    return activity_lengths_schema.ActivityLengthsRead.model_validate(orm_length)


def to_orm(
    length: activity_lengths_contracts.ActivityLengthsCreate, activity_id: uuid.UUID
) -> activity_lengths_models.ActivityLengths:
    """Build an ORM row from a length schema.

    Args:
        length: The length.
        activity_id: The parent activity ID.

    Returns:
        An unsaved ActivityLengths ORM instance.
    """
    return activity_lengths_models.ActivityLengths(
        activity_id=activity_id,
        number=length.number,
        lap_number=length.lap_number,
        duration=length.duration,
        strokes=length.strokes,
        swim_stroke=None if length.swim_stroke is None else length.swim_stroke.stored,
    )
