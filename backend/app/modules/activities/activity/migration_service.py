"""The activity operations the data migrations need, and nothing else.

Imported only by ``app/migrations``. Each write is a wrapper that owns its commit, which CRUD never performs.
"""

import uuid
from collections.abc import Sequence

import core.database as core_database
import modules.activities.activity.service as activity_service


def make_private(activity_ids: Sequence[uuid.UUID]) -> int:
    """Make activities private in one transaction of its own, each with its audit row and ``activity.updated``.

    An activity that is gone or already private is left as it is, so a run that stopped can be repeated.

    Args:
        activity_ids: The activities.

    Returns:
        How many were made private.
    """
    with core_database.SessionLocal() as db:
        changed = sum(
            activity_service.make_private(activity_id, db, source="migration:make_private")
            for activity_id in activity_ids
        )
        db.commit()
    return changed
