"""Activity lengths CRUD operations."""

import uuid
from collections.abc import Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

import core.pagination as core_pagination
import modules.activities.activity_lengths.contracts as activity_lengths_contracts
import modules.activities.activity_lengths.models as activity_lengths_models
import modules.activities.activity_lengths.schema as activity_lengths_schema
import modules.activities.activity_lengths.serializers as activity_lengths_serializers


def get_activity_lengths(
    activity_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = 200,
) -> list[activity_lengths_schema.ActivityLengthsRead]:
    """Retrieve one page of an activity's pool lengths, in the order they were swum.

    Performs no access check: whether the caller may read these rows is decided
    by :mod:`modules.activities.activity_lengths.service`.

    Args:
        activity_id: The activity ID.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page of lengths, empty when the activity has none.
    """
    stmt = (
        select(activity_lengths_models.ActivityLengths)
        .where(activity_lengths_models.ActivityLengths.activity_id == activity_id)
        # The id only breaks a tie so paging is stable.
        .order_by(activity_lengths_models.ActivityLengths.number, activity_lengths_models.ActivityLengths.id)
        .offset(core_pagination.page_offset(page_number, num_records))
        .limit(num_records)
    )
    return [activity_lengths_serializers.to_read_schema(length) for length in db.scalars(stmt).all()]


def count_activity_lengths(activity_id: uuid.UUID, db: Session) -> int:
    """Count an activity's lengths.

    Args:
        activity_id: The activity ID.
        db: Database session.

    Returns:
        The total number of lengths.
    """
    stmt = select(func.count()).select_from(
        select(activity_lengths_models.ActivityLengths.id)
        .where(activity_lengths_models.ActivityLengths.activity_id == activity_id)
        .subquery()
    )
    return db.scalar(stmt) or 0


def get_activities_lengths(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> list[activity_lengths_schema.ActivityLengthsRead]:
    """Retrieve the lengths of several activities at once.

    Performs no access check and joins no parent row: which activities the
    caller may read is decided before this is reached, by the activities
    integration service that owns them.

    Args:
        activity_ids: The activities to read, already scoped to the caller.
        db: Database session.

    Returns:
        The lengths of those activities, empty when there are none.
    """
    if not activity_ids:
        return []

    stmt = select(activity_lengths_models.ActivityLengths).where(
        activity_lengths_models.ActivityLengths.activity_id.in_(activity_ids)
    )
    return [activity_lengths_serializers.to_read_schema(row) for row in db.scalars(stmt).all()]


def create_activity_lengths(
    lengths: Sequence[activity_lengths_contracts.ActivityLengthsCreate],
    activity_id: uuid.UUID,
    db: Session,
) -> None:
    """Stage lengths for an activity (flushed, not committed).

    Args:
        lengths: The lengths.
        activity_id: The parent activity ID.
        db: Database session.
    """
    db.add_all([activity_lengths_serializers.to_orm(length, activity_id) for length in lengths])
    db.flush()


def delete_activity_lengths(activity_id: uuid.UUID, db: Session) -> None:
    """Stage the removal of every length of an activity (flushed, not committed).

    Args:
        activity_id: The parent activity ID.
        db: Database session.
    """
    db.execute(
        delete(activity_lengths_models.ActivityLengths).where(
            activity_lengths_models.ActivityLengths.activity_id == activity_id
        )
    )
    db.flush()
