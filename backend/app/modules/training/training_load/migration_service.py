"""The training-load operations the training efforts data migration needs, and nothing else.

Imported only by ``app/migrations``. Each operation opens its own session.
"""

import uuid
from datetime import datetime

import core.database as core_database
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.training.training_load.crud as training_load_crud
import modules.training.training_load.service as training_load_service


def count_activities_after(after: uuid.UUID | None) -> int:
    """Count the activities that have samples, in id order after a position.

    Args:
        after: Count the activities after this id; ``None`` from the first.

    Returns:
        The number of such activities.
    """
    with core_database.SessionLocal() as db:
        return activity_streams_integration.count_activities_with_samples(db, after_id=after)


def list_samples_stamps_after(after: uuid.UUID | None, limit: int) -> list[tuple[uuid.UUID, datetime]]:
    """List the activities that have samples, with when each was stored, in id order after a position.

    Args:
        after: List the activities after this id; ``None`` from the first.
        limit: The most pairs to return.

    Returns:
        ``(activity_id, stored_at)`` pairs.
    """
    with core_database.SessionLocal() as db:
        return activity_streams_integration.list_samples_stamps(db, after_id=after, limit=limit)


def settle_effort_if_missing(activity_id: uuid.UUID, samples_stored_at: datetime) -> bool:
    """Store an activity's effort unless it has a current one.

    Args:
        activity_id: The activity.
        samples_stored_at: When the activity's samples were stored, as listed.

    Returns:
        ``True`` when an effort was stored; ``False`` when the activity already had a current one, or it is gone,
        has no owner, is multisport or has no samples.
    """
    with core_database.SessionLocal() as db:
        trim_windows = activity_integration.get_trim_windows([activity_id], db)
        if activity_id in training_load_crud.list_current_effort_ids(
            {activity_id: samples_stored_at}, db, trim_windows=trim_windows
        ):
            return False
        return training_load_service.settle_effort(activity_id, db)
