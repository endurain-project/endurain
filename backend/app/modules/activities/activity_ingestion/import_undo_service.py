"""Show what a bulk import did, and undo it.

An import records each activity, gear, component and health record it touched (:mod:`.import_item_crud`). Undoing it
deletes what it created and nothing else depends on; :func:`_review` decides that, for the preview a client reads and
again for the job, which rechecks each batch in the transaction that deletes it.

The undo never runs on an API thread. On the durable profile (``JOBS_ENABLED``) a worker runs it, surviving a
restart; otherwise the ingestion pool does. It deletes the activities a batch per transaction, each under the owner's
matching lock so no import or sync adds to an activity between the check and the delete. One last transaction deletes
the components, the gear and the health records, frees the import's ``Idempotency-Key`` so the same archive can be
imported again, and writes the audit row. What is deleted loses its item, so a job a worker died in is simply run again.
"""

import contextlib
import itertools
import operator
import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta

import jasil.audit as jasil_audit
from sqlalchemy.orm import Session

import core.database as core_database
import core.exceptions as core_exceptions
import core.job_status as core_job_status
import core.logger as core_logger
import core.pagination as core_pagination
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_ingestion.audit_actions as activity_ingestion_audit_actions
import modules.activities.activity_ingestion.bulk_import_service as activity_ingestion_bulk_import_service
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.activities.activity_ingestion.crud as activity_ingestion_crud
import modules.activities.activity_ingestion.dispatch_service as activity_ingestion_dispatch_service
import modules.activities.activity_ingestion.event_publishers as activity_ingestion_event_publishers
import modules.activities.activity_ingestion.events as activity_ingestion_events
import modules.activities.activity_ingestion.import_item_crud as import_item_crud
import modules.activities.activity_ingestion.import_undo_state_store as import_undo_state_store
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.gears.gear.integration_service as gears_integration
import modules.gears.gear_components.integration_service as gear_components_integration
import modules.health.health_sleep.integration_service as health_sleep_integration
import modules.health.health_steps.integration_service as health_steps_integration
import modules.health.health_weight.integration_service as health_weight_integration
import modules.server_settings.integration_service as server_settings_integration

logger = core_logger.get_logger(__name__)

_Status = core_job_status.JobState
_Kind = activity_ingestion_constants.ImportItemKind
_Reason = activity_ingestion_constants.ImportItemKeptReason
_Counts = activity_ingestion_contracts.ImportItemCounts
_Item = activity_ingestion_schema.BulkImportItemRead

#: How the health records of each kind are named by an item, read and deleted.
_HEALTH = (
    (
        _Kind.STEPS,
        operator.attrgetter("health_steps_id"),
        health_steps_integration.list_stored_health_steps,
        health_steps_integration.delete_stored_health_steps,
    ),
    (
        _Kind.WEIGHT,
        operator.attrgetter("health_weight_id"),
        health_weight_integration.list_stored_health_weight,
        health_weight_integration.delete_stored_health_weight,
    ),
    (
        _Kind.SLEEP,
        operator.attrgetter("health_sleep_id"),
        health_sleep_integration.list_stored_health_sleep,
        health_sleep_integration.delete_stored_health_sleep,
    ),
)


def _get_import(
    import_id: uuid.UUID, user_id: uuid.UUID, db: Session
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Read one of the user's bulk imports.

    Raises:
        NotFoundError: If the user has no such bulk import.
    """
    job = activity_ingestion_crud.get_ingestion_job(import_id, user_id, db)
    if job is None or job.kind != activity_ingestion_constants.IngestionJobKind.BULK_IMPORT.job_kind:
        raise core_exceptions.NotFoundError("Bulk import not found")
    return job


def _review_activities(
    items: Sequence[activity_ingestion_contracts.ImportItem], user_id: uuid.UUID, db: Session
) -> list[_Item]:
    """Describe the activities among an import's items, each with why an undo keeps it."""
    of_activity = {item.activity_id: item for item in items if item.activity_id is not None}
    if not of_activity:
        return []
    found = {
        activity.id: activity
        for activity in activity_integration.list_imported_activities(list(of_activity), user_id, db)
    }
    reviewed = []
    for activity_id, item in of_activity.items():
        activity = found.get(activity_id)
        if activity is None:
            continue
        reason = None
        if item.outcome != activity_ingestion_constants.ImportItemOutcome.CREATED:
            reason = _Reason.NOT_CREATED
        elif activity.is_leg:
            reason = _Reason.MULTISPORT_LEG
        elif item.in_other_import:
            reason = _Reason.LATER_IMPORT
        elif activity.has_other_source:
            reason = _Reason.OTHER_SOURCE
        reviewed.append(
            _Item(
                kind=_Kind.ACTIVITY,
                id=activity.id,
                name=activity.name,
                activity_type=activity.activity_type,
                start_time=activity.start_time,
                outcome=item.outcome,
                changed=activity.changed,
                kept_reason=reason,
            )
        )
    return reviewed


def _review_gear(
    items: Sequence[activity_ingestion_contracts.ImportItem],
    deleted_activity_ids: Sequence[uuid.UUID],
    user_id: uuid.UUID,
    db: Session,
) -> list[_Item]:
    """Describe the gear and components among an import's items, each with why an undo keeps it.

    A component on a gear the import did not create is deleted on its own.
    """
    gear_ids = {item.gear_id for item in items if item.gear_id is not None}
    component_ids = {item.component_id for item in items if item.component_id is not None}
    if not gear_ids and not component_ids:
        return []
    components = gear_components_integration.get_gear_components_user(user_id, db)
    in_use = activity_integration.list_gear_used_outside(gear_ids, deleted_activity_ids, user_id, db)
    with_others = {component.gear_id for component in components if component.id not in component_ids}
    kept = gear_ids & (in_use | with_others)
    created = activity_ingestion_constants.ImportItemOutcome.CREATED
    reviewed = []
    for gear in gears_integration.get_gear_user(user_id, db):
        if gear.id not in gear_ids:
            continue
        reason = None
        if gear.id in in_use:
            reason = _Reason.GEAR_IN_USE
        elif gear.id in kept:
            reason = _Reason.GEAR_HAS_OTHER_COMPONENTS
        reviewed.append(_Item(kind=_Kind.GEAR, id=gear.id, name=gear.nickname, outcome=created, kept_reason=reason))
    reviewed.extend(
        _Item(
            kind=_Kind.COMPONENT,
            id=component.id,
            name=f"{component.brand} {component.model}",
            outcome=created,
            kept_reason=_Reason.GEAR_KEPT if component.gear_id in kept else None,
        )
        for component in components
        if component.id in component_ids
    )
    return reviewed


def _review_health(
    items: Sequence[activity_ingestion_contracts.ImportItem], user_id: uuid.UUID, db: Session, *, lock: bool = False
) -> list[_Item]:
    """Describe the health records among an import's items, each with why an undo keeps it.

    Args:
        items: The import's items.
        user_id: The records' owner.
        db: Database session.
        lock: Whether to keep a sync from the records until the transaction ends.
    """
    reviewed = []
    for kind, record_id_of, list_stored, _ in _HEALTH:
        of_record = {record_id_of(item): item for item in items if record_id_of(item) is not None}
        for record in list_stored(of_record, user_id, db, lock=lock) if of_record else []:
            item = of_record[record.id]
            reason = None
            if item.outcome != activity_ingestion_constants.ImportItemOutcome.CREATED:
                reason = _Reason.NOT_CREATED
            elif item.in_other_import:
                reason = _Reason.LATER_IMPORT
            elif record.changed:
                # Only a sync changes the record of a provider's source: the user cannot edit it.
                reason = _Reason.OTHER_SOURCE
            reviewed.append(
                _Item(kind=kind, id=record.id, name=None, date=record.date, outcome=item.outcome, kept_reason=reason)
            )
    return reviewed


def _review(import_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> list[_Item]:
    """Describe what is left of an import, the activities first, each with why an undo keeps it."""
    items = import_item_crud.list_items(import_id, db)
    activities = _review_activities(items, user_id, db)
    gear = _review_gear(items, _deletable(activities, _Kind.ACTIVITY), user_id, db)
    return activities + gear + _review_health(items, user_id, db)


def _deletable(items: Sequence[_Item], kind: activity_ingestion_constants.ImportItemKind) -> list[uuid.UUID]:
    return [item.id for item in items if item.kind == kind and item.kept_reason is None]


def _count(items: Sequence[_Item]) -> activity_ingestion_schema.BulkImportItemCounts:
    kinds = [item.kind for item in items]
    return activity_ingestion_schema.BulkImportItemCounts(
        activities=kinds.count(_Kind.ACTIVITY),
        gear=kinds.count(_Kind.GEAR),
        components=kinds.count(_Kind.COMPONENT),
        health_records=sum(kinds.count(kind) for kind, *_ in _HEALTH),
    )


def _undo_until(finished_at: datetime | None, db: Session) -> datetime | None:
    """Return when an import's record is pruned, and with it the way to undo it; None when no prune is due."""
    retention_days = server_settings_integration.get_record_retention(db).jobs_days
    return finished_at + timedelta(days=retention_days) if finished_at is not None and retention_days else None


def scopes_beyond_activities(import_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> tuple[str, ...]:
    """Return the scopes reading or undoing a user's bulk import needs besides ``activities:write``.

    Args:
        import_id: The bulk import.
        user_id: The authenticated user.
        db: Database session.

    Returns:
        The scopes that starting the import needs.

    Raises:
        NotFoundError: If the user has no such bulk import.
    """
    source = _get_import(import_id, user_id, db).import_source
    return activity_ingestion_bulk_import_service.scopes_beyond_activities(
        source or activity_ingestion_bulk_import_service.GENERIC_FORMAT_NAME
    )


def read_import(import_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> activity_ingestion_schema.BulkImportRead:
    """Sum up what is left of a user's bulk import and what undoing it would do.

    Args:
        import_id: The bulk import.
        user_id: The authenticated user.
        db: Database session.

    Returns:
        The summary.

    Raises:
        NotFoundError: If the user has no such bulk import.
    """
    job = _get_import(import_id, user_id, db)
    items = _review(import_id, user_id, db)
    deleted = [item for item in items if item.kept_reason is None]
    return activity_ingestion_schema.BulkImportRead(
        id=import_id,
        total=_count(items),
        undo_deletes=_count(deleted),
        undo_keeps=_count([item for item in items if item.kept_reason is not None]),
        undo_deletes_changed=sum(item.changed for item in deleted),
        undo_until=_undo_until(job.finished_at, db),
    )


def list_import_items(
    import_id: uuid.UUID, user_id: uuid.UUID, db: Session, *, page_number: int, num_records: int
) -> core_pagination.Page[activity_ingestion_schema.BulkImportItemRead]:
    """Read a page of what is left of a user's bulk import: activities, then gear, components and health records.

    Args:
        import_id: The bulk import.
        user_id: The authenticated user.
        db: Database session.
        page_number: Page number (1-indexed).
        num_records: Records per page.

    Returns:
        The page.

    Raises:
        NotFoundError: If the user has no such bulk import.
    """
    _get_import(import_id, user_id, db)
    # Whether a gear stays depends on every activity of the import, so the whole import is reviewed for any page.
    items = _review(import_id, user_id, db)
    start = core_pagination.page_offset(page_number, num_records)
    return core_pagination.Page.build(items[start : start + num_records], len(items), page_number, num_records)


def request_undo(
    import_id: uuid.UUID, user_id: uuid.UUID, states: import_undo_state_store.ImportUndoStateStore, db: Session
) -> activity_ingestion_schema.BulkImportUndoStatus:
    """Queue the undo of a user's bulk import that has ended.

    Args:
        import_id: The bulk import.
        user_id: The authenticated user.
        states: Shared store of the undo's state.
        db: Database session.

    Returns:
        The undo's initial status.

    Raises:
        NotFoundError: If the user has no such bulk import.
        JobAlreadyRunningError: When the import, or an undo of it, is still running.
        PoolFullError: When there is no durable worker and the in-process pool is full.
    """
    job = _get_import(import_id, user_id, db)
    if job.status in core_job_status.PENDING_STATES:
        raise core_exceptions.JobAlreadyRunningError("This import is still running", job_id=import_id)
    activity_ingestion_dispatch_service.require_capacity()
    created = import_item_crud.count_created(import_id, db)
    undo = states.begin(import_id, user_id, created)
    payload = activity_ingestion_events.BulkImportUndoRequestedPayload(
        user_id=user_id, import_id=import_id, job_id=undo.id
    )
    try:
        jasil_audit.stage(
            db,
            activity_ingestion_audit_actions.IMPORT_UNDO,
            target_type="activity_ingestion_job",
            target_id=str(import_id),
            target_owner_id=str(user_id),
            details=activity_ingestion_audit_actions.ImportUndoDetails(**created._asdict()),
        )
        activity_ingestion_dispatch_service.commit_or_publish(
            db,
            publish=lambda commit: activity_ingestion_event_publishers.publish_bulk_import_undo_requested(
                payload, db, commit=commit
            ),
        )
        activity_ingestion_dispatch_service.run_in_background(run_undo, payload, states)
    except BaseException:
        # The undo never started, so nothing else would finish its claim.
        states.record(import_id, undo.id, _Status.FAILED)
        raise
    logger.info("Bulk import undo queued", extra=core_logger.context(user_id=user_id, import_id=import_id))
    return to_status(undo, import_undo_state_store.ImportUndoState(status=_Status.QUEUED, created=created))


def to_status(
    job: core_job_status.JobRef, state: import_undo_state_store.ImportUndoState
) -> activity_ingestion_schema.BulkImportUndoStatus:
    """Build the status a client reads from an undo's job and state.

    Args:
        job: The undo's job, whose subject is the bulk import.
        state: Its recorded state.

    Returns:
        The status.
    """
    return activity_ingestion_schema.BulkImportUndoStatus.model_validate(
        {
            **job.envelope(),
            "status": state.status,
            "bulk_import_id": job.subject,
            "deleted": state.deleted._asdict(),
        }
    )


def run_undo(
    payload: activity_ingestion_events.BulkImportUndoRequestedPayload,
    states: import_undo_state_store.ImportUndoStateStore,
    *,
    will_retry: bool = False,
) -> None:
    """Undo a bulk import and record the outcome. Blocking; call it from a worker.

    An undo that raised and will be retried by a durable worker stays ``QUEUED`` with its claim held. One nothing
    will retry is ``FAILED`` and its claim is released, so the user can ask again.

    Args:
        payload: The bulk import to undo and its owner.
        states: Shared store of the undo's state.
        will_retry: Whether a durable worker runs this again if it raises.

    Raises:
        Exception: Whatever the undo raised, when ``will_retry``, so the worker runs it again.
    """
    import_id, job_id = payload.import_id, payload.job_id
    state = states.get(import_id, job_id)
    if state is None or state.status not in core_job_status.PENDING_STATES:
        logger.debug("Skipped a bulk import undo that is not pending", extra=core_logger.context(import_id=import_id))
        return
    states.record(import_id, job_id, _Status.RUNNING)
    context = core_logger.context(user_id=payload.user_id, import_id=import_id)
    try:
        _delete_activities(payload, state.created, states)
        deleted = _finish(payload, state.created)
    except Exception as err:
        if will_retry:
            logger.warning("Bulk import undo failed; it will be retried", exc_info=err, extra=context)
            states.record(import_id, job_id, _Status.QUEUED)
            raise
        logger.error("Bulk import undo failed", exc_info=err, extra=context)
        close_undo(payload, states)
        return
    states.record(import_id, job_id, _Status.SUCCEEDED, deleted)


def _deleted_so_far(import_id: uuid.UUID, created: _Counts, db: Session) -> _Counts:
    """Count what is gone of an import since its undo was asked for, whichever run of the job deleted it."""
    left = import_item_crud.count_created(import_id, db)
    return _Counts(*(before - now for before, now in zip(created, left, strict=True)))


def _delete_activities(
    payload: activity_ingestion_events.BulkImportUndoRequestedPayload,
    created: _Counts,
    states: import_undo_state_store.ImportUndoStateStore,
) -> None:
    """Delete the activities an undo may, a batch per transaction, rechecking each batch under the matching lock."""
    import_id, user_id = payload.import_id, payload.user_id
    with core_database.SessionLocal() as db:
        items = import_item_crud.list_items(import_id, db)
        chosen = _deletable(_review_activities(items, user_id, db), _Kind.ACTIVITY)
    for batch in itertools.batched(chosen, activity_ingestion_constants.IMPORT_UNDO_BATCH_SIZE, strict=False):
        with core_database.SessionLocal() as db:
            activity_integration.lock_user_matching(user_id, db)
            items = import_item_crud.list_items(import_id, db, activity_ids=batch)
            activity_integration.delete_activities(
                _deletable(_review_activities(items, user_id, db), _Kind.ACTIVITY),
                user_id,
                db,
                source=activity_ingestion_constants.IMPORT_UNDO_SOURCE,
            )
            deleted = _deleted_so_far(import_id, created, db)
            db.commit()
        states.record(import_id, payload.job_id, _Status.RUNNING, deleted)
        logger.debug(
            "Deleted a batch of a bulk import's activities",
            extra=core_logger.context(import_id=import_id, batch=len(batch), deleted=deleted.activities),
        )


def _finish(payload: activity_ingestion_events.BulkImportUndoRequestedPayload, created: _Counts) -> _Counts:
    """Delete the components, gear and health records an undo may, free the import's key and write the audit row.

    Returns:
        What the undo deleted in all.
    """
    import_id, user_id = payload.import_id, payload.user_id
    with core_database.SessionLocal() as db:
        items = import_item_crud.list_items(import_id, db)
        for gear_id in sorted(item.gear_id for item in items if item.gear_id is not None):
            # A gear deleted meanwhile needs no lock: the items are read again below, without it.
            with contextlib.suppress(core_exceptions.NotFoundError):
                gears_integration.lock_gear(gear_id, user_id, db)
        reviewed = _review_gear(import_item_crud.list_items(import_id, db), [], user_id, db)
        gear_components_integration.delete_gear_components(_deletable(reviewed, _Kind.COMPONENT), user_id, db)
        for gear_id in _deletable(reviewed, _Kind.GEAR):
            gears_integration.delete_unused_gear(gear_id, user_id, db)
        health = _review_health(items, user_id, db, lock=True)
        for kind, _, _, delete_stored in _HEALTH:
            delete_stored(_deletable(health, kind), user_id, db)
        activity_ingestion_crud.release_idempotency_key(import_id, db)
        deleted = _deleted_so_far(import_id, created, db)
        _stage_end(payload, jasil_audit.Outcome.SUCCESS, deleted, db)
        db.commit()
    logger.info(
        "Bulk import undone", extra=core_logger.context(user_id=user_id, import_id=import_id, **deleted._asdict())
    )
    return deleted


def _stage_end(
    payload: activity_ingestion_events.BulkImportUndoRequestedPayload,
    outcome: jasil_audit.Outcome,
    deleted: _Counts,
    db: Session,
) -> None:
    """Stage the audit row of an undo that ended; the system is the actor, as no request runs it."""
    jasil_audit.stage(
        db,
        activity_ingestion_audit_actions.IMPORT_UNDO_COMPLETE,
        outcome=outcome,
        target_type="activity_ingestion_job",
        target_id=str(payload.import_id),
        target_owner_id=str(payload.user_id),
        details=activity_ingestion_audit_actions.ImportUndoDetails(**deleted._asdict()),
    )


def close_undo(
    payload: activity_ingestion_events.BulkImportUndoRequestedPayload,
    states: import_undo_state_store.ImportUndoStateStore,
) -> None:
    """Fail an undo that nothing will run again, so the user can ask again. One that is not pending is left alone.

    Args:
        payload: The bulk import that was to be undone.
        states: Shared store of the undo's state.
    """
    state = states.get(payload.import_id, payload.job_id)
    if state is None or state.status not in core_job_status.PENDING_STATES:
        return
    deleted = None
    try:
        with core_database.SessionLocal() as db:
            deleted = _deleted_so_far(payload.import_id, state.created, db)
            _stage_end(payload, jasil_audit.Outcome.FAILURE, deleted, db)
            db.commit()
    finally:
        # The claim is freed even when the database that failed the undo still does not answer.
        states.record(payload.import_id, payload.job_id, _Status.FAILED, deleted)
    logger.warning(
        "Closed a bulk import undo as failed",
        extra=core_logger.context(user_id=payload.user_id, import_id=payload.import_id, **deleted._asdict()),
    )
