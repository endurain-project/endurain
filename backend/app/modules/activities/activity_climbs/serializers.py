"""ORM↔schema transformation for activity climbs.

``crud`` calls these at its edges so ORM rows never leave the persistence layer.
"""

import uuid

import modules.activities.activity_climbs.constants as activity_climbs_constants
import modules.activities.activity_climbs.contracts as activity_climbs_contracts
import modules.activities.activity_climbs.models as activity_climbs_models
import modules.activities.activity_climbs.schema as activity_climbs_schema


def to_export_schema(orm_climb: activity_climbs_models.ActivityClimbs) -> activity_climbs_schema.ActivityClimbsExport:
    """Convert an ORM row to its profile-export schema, which carries the grade's code.

    Args:
        orm_climb: The ORM row to convert.

    Returns:
        The export schema.
    """
    return activity_climbs_schema.ActivityClimbsExport.model_validate(orm_climb)


def to_read_schema(orm_climb: activity_climbs_models.ActivityClimbs) -> activity_climbs_schema.ActivityClimbsRead:
    """Convert an ORM row to its read schema, which names the grade.

    Args:
        orm_climb: The ORM row to convert.

    Returns:
        The read schema.
    """
    climb = to_export_schema(orm_climb)
    return activity_climbs_schema.ActivityClimbsRead(
        **climb.model_dump(exclude={"grade_code"}),
        grade=activity_climbs_constants.grade_name(climb.grade_scale, climb.grade_code),
        grade_rank=activity_climbs_constants.grade_rank(climb.grade_scale, climb.grade_code),
    )


def to_orm(
    climb: activity_climbs_contracts.ActivityClimbsCreate, activity_id: uuid.UUID
) -> activity_climbs_models.ActivityClimbs:
    """Build an ORM row from a climb schema.

    Args:
        climb: The climb.
        activity_id: The parent activity ID.

    Returns:
        An unsaved ActivityClimbs ORM instance.
    """
    return activity_climbs_models.ActivityClimbs(
        activity_id=activity_id,
        start_time=climb.start_time,
        duration=climb.duration,
        grade_scale=None if climb.grade_scale is None else climb.grade_scale.stored,
        grade_code=climb.grade_code,
        completed=climb.completed,
        sent=climb.sent,
        falls=climb.falls,
    )
