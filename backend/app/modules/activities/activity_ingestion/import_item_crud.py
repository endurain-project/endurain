"""Persistence for the items of a bulk import: the activities, gear and components it touched."""

import uuid
from collections.abc import Collection, Sequence

from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, aliased

import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.activities.activity_ingestion.models as activity_ingestion_models


def _record(job_id: uuid.UUID, rows: Sequence[dict[str, object]], db: Session) -> None:
    """Stage items of an import, leaving out the ones that name something the import already recorded."""
    if rows:
        db.execute(
            pg_insert(activity_ingestion_models.ActivityIngestionJobItem)
            .values([{"id": uuid.uuid7(), "job_id": job_id, **row} for row in rows])
            .on_conflict_do_nothing()
        )


def record_activities(
    job_id: uuid.UUID,
    activity_ids: Sequence[uuid.UUID],
    outcome: activity_ingestion_constants.ImportItemOutcome,
    db: Session,
) -> None:
    """Stage what an import did to some activities; an activity it already recorded keeps its first outcome.

    Args:
        job_id: The bulk import.
        activity_ids: The activities, staged in the same session.
        outcome: What the import did to them.
        db: Database session; the caller commits.
    """
    _record(job_id, [{"activity_id": activity_id, "outcome": outcome.value} for activity_id in activity_ids], db)


def record_gear(
    job_id: uuid.UUID, gear_ids: Sequence[uuid.UUID], component_ids: Sequence[uuid.UUID], db: Session
) -> None:
    """Stage the gear and gear components an import created.

    Args:
        job_id: The bulk import.
        gear_ids: The gear, staged in the same session.
        component_ids: The components, staged in the same session.
        db: Database session; the caller commits.
    """
    created = activity_ingestion_constants.ImportItemOutcome.CREATED.value
    _record(job_id, [{"gear_id": gear_id, "outcome": created} for gear_id in gear_ids], db)
    _record(job_id, [{"component_id": component_id, "outcome": created} for component_id in component_ids], db)


def list_items(
    job_id: uuid.UUID, db: Session, *, activity_ids: Collection[uuid.UUID] | None = None
) -> list[activity_ingestion_contracts.ImportItem]:
    """List what is left of an import, in the order it was imported.

    Args:
        job_id: The bulk import.
        db: Database session.
        activity_ids: When given, only the items of these activities.

    Returns:
        The items whose activity, gear or component still exists.
    """
    items = activity_ingestion_models.ActivityIngestionJobItem
    other = aliased(items)
    # An activity the import created can only be named by an import that ran after it.
    in_other_import = exists(select(other.id).where(other.activity_id == items.activity_id, other.job_id != job_id))
    stmt = (
        select(items.outcome, items.activity_id, items.gear_id, items.component_id, in_other_import)
        .where(items.job_id == job_id)
        .order_by(items.id)
    )
    if activity_ids is not None:
        stmt = stmt.where(items.activity_id.in_(activity_ids))
    return [
        activity_ingestion_contracts.ImportItem(
            outcome=activity_ingestion_constants.ImportItemOutcome(outcome),
            activity_id=activity_id,
            gear_id=gear_id,
            component_id=component_id,
            in_other_import=named_again,
        )
        for outcome, activity_id, gear_id, component_id, named_again in db.execute(stmt)
    ]


def count_created(job_id: uuid.UUID, db: Session) -> activity_ingestion_contracts.ImportItemCounts:
    """Count what an import created and still exists.

    Args:
        job_id: The bulk import.
        db: Database session.

    Returns:
        How many of each kind.
    """
    items = activity_ingestion_models.ActivityIngestionJobItem
    activities, gear, components = db.execute(
        select(func.count(items.activity_id), func.count(items.gear_id), func.count(items.component_id)).where(
            items.job_id == job_id, items.outcome == activity_ingestion_constants.ImportItemOutcome.CREATED.value
        )
    ).one()
    return activity_ingestion_contracts.ImportItemCounts(activities, gear, components)
