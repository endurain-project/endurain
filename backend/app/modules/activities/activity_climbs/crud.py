"""Activity climbs CRUD operations."""

import uuid
from collections.abc import Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

import core.pagination as core_pagination
import modules.activities.activity_climbs.contracts as activity_climbs_contracts
import modules.activities.activity_climbs.models as activity_climbs_models
import modules.activities.activity_climbs.schema as activity_climbs_schema
import modules.activities.activity_climbs.serializers as activity_climbs_serializers


def get_activity_climbs(
    activity_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = 200,
) -> list[activity_climbs_schema.ActivityClimbsRead]:
    """Retrieve one page of an activity's climbs, in recorded order.

    Performs no access check: whether the caller may read these rows is decided
    by :mod:`modules.activities.activity_climbs.service`.

    Args:
        activity_id: The activity ID.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page of climbs, empty when the activity has none.
    """
    stmt = (
        select(activity_climbs_models.ActivityClimbs)
        .where(activity_climbs_models.ActivityClimbs.activity_id == activity_id)
        # Climbs are read in start order; the id only breaks a tie so paging is stable.
        .order_by(activity_climbs_models.ActivityClimbs.start_time, activity_climbs_models.ActivityClimbs.id)
        .offset(core_pagination.page_offset(page_number, num_records))
        .limit(num_records)
    )
    return [activity_climbs_serializers.to_read_schema(climb) for climb in db.scalars(stmt).all()]


def count_activity_climbs(activity_id: uuid.UUID, db: Session) -> int:
    """Count an activity's climbs.

    Args:
        activity_id: The activity ID.
        db: Database session.

    Returns:
        The total number of climbs.
    """
    stmt = select(func.count()).select_from(
        select(activity_climbs_models.ActivityClimbs.id)
        .where(activity_climbs_models.ActivityClimbs.activity_id == activity_id)
        .subquery()
    )
    return db.scalar(stmt) or 0


def get_activities_climbs(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> list[activity_climbs_schema.ActivityClimbsExport]:
    """Retrieve the climbs of several activities at once.

    Performs no access check and joins no parent row: which activities the
    caller may read is decided before this is reached, by the activities
    integration service that owns them.

    Args:
        activity_ids: The activities to read, already scoped to the caller.
        db: Database session.

    Returns:
        The climbs of those activities, empty when there are none.
    """
    if not activity_ids:
        return []

    stmt = select(activity_climbs_models.ActivityClimbs).where(
        activity_climbs_models.ActivityClimbs.activity_id.in_(activity_ids)
    )
    return [activity_climbs_serializers.to_export_schema(row) for row in db.scalars(stmt).all()]


def create_activity_climbs(
    climbs: Sequence[activity_climbs_contracts.ActivityClimbsCreate],
    activity_id: uuid.UUID,
    db: Session,
) -> None:
    """Stage climbs for an activity (flushed, not committed).

    Args:
        climbs: The climbs.
        activity_id: The parent activity ID.
        db: Database session.
    """
    db.add_all([activity_climbs_serializers.to_orm(climb, activity_id) for climb in climbs])
    db.flush()


def delete_activity_climbs(activity_id: uuid.UUID, db: Session) -> None:
    """Stage the removal of every climb of an activity (flushed, not committed).

    Args:
        activity_id: The parent activity ID.
        db: Database session.
    """
    db.execute(
        delete(activity_climbs_models.ActivityClimbs).where(
            activity_climbs_models.ActivityClimbs.activity_id == activity_id
        )
    )
    db.flush()
