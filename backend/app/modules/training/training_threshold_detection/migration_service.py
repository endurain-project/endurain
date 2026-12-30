"""The threshold detection operations the replay data migration needs.

Imported only by ``app/migrations``. Each operation opens its own session, and settling a user owns its commit, which
CRUD never performs.
"""

import uuid

import core.database as core_database
import modules.activities.activity.integration_service as activity_integration
import modules.training.training_threshold_detection.service as detection_service


def count_owners_after(after: uuid.UUID | None) -> int:
    """Count the users who own activities after a position, in id order.

    Args:
        after: Count the users after this id; ``None`` counts them all.

    Returns:
        How many there are.
    """
    with core_database.SessionLocal() as db:
        return activity_integration.count_owners_after(after, db)


def list_owner_ids_after(after: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    """List the users who own activities, in id order, after a position.

    Args:
        after: The last id of the previous page, or ``None`` for the first page.
        limit: The most ids to return.

    Returns:
        The user ids.
    """
    with core_database.SessionLocal() as db:
        return activity_integration.list_owner_ids_after(after, limit, db)


def settle_user(user_id: uuid.UUID) -> int:
    """Detect a user's thresholds from all their activities, in one transaction.

    Args:
        user_id: The athlete.

    Returns:
        The number of detected values inserted, updated or deleted.
    """
    with core_database.SessionLocal() as db:
        return detection_service.settle_user(user_id, db)
