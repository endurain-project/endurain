"""The activity-streams operations the track overview data migration needs, and nothing else.

Imported only by ``app/migrations``. Each write is a wrapper that owns its commit, which CRUD never performs.
"""

import uuid

import core.database as core_database
import modules.activities.activity_streams.crud as activity_streams_crud


def fill_track_overviews_after(after: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    """Compute the track overview of a batch of the samples that have none, in activity order, and commit it.

    Args:
        after: Fill the samples of the activities after this id; ``None`` from the first.
        limit: The most samples rows to fill.

    Returns:
        The activities whose samples were filled, in id order; empty when none is left after the position.
    """
    with core_database.SessionLocal() as db:
        batch = activity_streams_crud.get_samples_without_overview_after(after, limit, db)
        activity_streams_crud.set_track_overviews(batch, db)
        db.commit()
    return [positions.activity_id for positions in batch]


def count_samples_without_overview_after(after: uuid.UUID | None) -> int:
    """Count the samples without a track overview yet, after a position in activity order.

    Args:
        after: Count the samples of the activities after this id; ``None`` counts them all.

    Returns:
        How many there are.
    """
    with core_database.SessionLocal() as db:
        return activity_streams_crud.count_samples_without_overview_after(after, db)
