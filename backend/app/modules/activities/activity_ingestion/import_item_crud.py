"""Persistence for the items of a bulk import: the activities, gear, components and health records it touched."""

import uuid
from collections.abc import Collection, Sequence

from sqlalchemy import exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, aliased

import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.activities.activity_ingestion.models as activity_ingestion_models

_Item = activity_ingestion_models.ActivityIngestionJobItem

#: The column that names a health record of each kind.
_HEALTH_COLUMNS = {
    activity_ingestion_constants.ImportItemKind.STEPS: _Item.health_steps_id,
    activity_ingestion_constants.ImportItemKind.WEIGHT: _Item.health_weight_id,
    activity_ingestion_constants.ImportItemKind.SLEEP: _Item.health_sleep_id,
}


def _record(job_id: uuid.UUID, rows: Sequence[dict[str, object]], db: Session) -> None:
    """Stage items of an import, leaving out the ones that name something the import already recorded."""
    if rows:
        db.execute(
            pg_insert(_Item)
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


def record_health(
    job_id: uuid.UUID, imported: Sequence[activity_ingestion_contracts.ImportedHealth], db: Session
) -> None:
    """Stage the health records an import created, and the ones it added values to.

    Args:
        job_id: The bulk import.
        imported: What the import did with each kind of record, the records staged in the same session.
        db: Database session; the caller commits.
    """
    outcomes = activity_ingestion_constants.ImportItemOutcome
    for health in imported:
        column = _HEALTH_COLUMNS[health.kind].key
        for record_ids, outcome in ((health.created, outcomes.CREATED), (health.updated, outcomes.ATTACHED)):
            _record(job_id, [{column: record_id, "outcome": outcome.value} for record_id in record_ids], db)


def list_items(
    job_id: uuid.UUID, db: Session, *, activity_ids: Collection[uuid.UUID] | None = None
) -> list[activity_ingestion_contracts.ImportItem]:
    """List what is left of an import, in the order it was imported.

    Args:
        job_id: The bulk import.
        db: Database session.
        activity_ids: When given, only the items of these activities.

    Returns:
        The items whose activity, gear, component or health record still exists.
    """
    other = aliased(_Item)
    # What the import created can only be named by an import that ran after it.
    in_other_import = exists(
        select(other.id).where(
            other.job_id != job_id,
            or_(
                other.activity_id == _Item.activity_id,
                *(getattr(other, column.key) == column for column in _HEALTH_COLUMNS.values()),
            ),
        )
    )
    stmt = (
        select(
            _Item.outcome,
            _Item.activity_id,
            _Item.gear_id,
            _Item.component_id,
            _Item.health_steps_id,
            _Item.health_weight_id,
            _Item.health_sleep_id,
            in_other_import,
        )
        .where(_Item.job_id == job_id)
        .order_by(_Item.id)
    )
    if activity_ids is not None:
        stmt = stmt.where(_Item.activity_id.in_(activity_ids))
    return [
        activity_ingestion_contracts.ImportItem(
            outcome=activity_ingestion_constants.ImportItemOutcome(outcome),
            activity_id=activity_id,
            gear_id=gear_id,
            component_id=component_id,
            health_steps_id=steps_id,
            health_weight_id=weight_id,
            health_sleep_id=sleep_id,
            in_other_import=named_again,
        )
        for (
            outcome,
            activity_id,
            gear_id,
            component_id,
            steps_id,
            weight_id,
            sleep_id,
            named_again,
        ) in db.execute(stmt)
    ]


def count_created(job_id: uuid.UUID, db: Session) -> activity_ingestion_contracts.ImportItemCounts:
    """Count what an import created and still exists.

    Args:
        job_id: The bulk import.
        db: Database session.

    Returns:
        How many of each kind.
    """
    created = activity_ingestion_constants.ImportItemOutcome.CREATED.value
    activities, gear, components, *health = db.execute(
        select(
            func.count(_Item.activity_id),
            func.count(_Item.gear_id),
            func.count(_Item.component_id),
            *(func.count(column) for column in _HEALTH_COLUMNS.values()),
        ).where(_Item.job_id == job_id, _Item.outcome == created)
    ).one()
    return activity_ingestion_contracts.ImportItemCounts(
        activities=activities, gear=gear, components=components, health_records=sum(health)
    )
