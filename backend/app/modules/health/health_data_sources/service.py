"""Application logic for the sources of health data.

Resolves which source a writer's records belong to and the order the sources of a metric are read in, and owns the
commit for the user's own requests. What other modules may consume lives in
:mod:`modules.health.health_data_sources.integration_service`.
"""

import uuid
from collections.abc import Callable, Sequence
from typing import Any

import jasil.audit as jasil_audit
from pydantic import ValidationError
from sqlalchemy.orm import Session

import core.etag as core_etag
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import modules.auth.api_keys.integration_service as api_keys_integration
import modules.health.health_data_sources.audit_actions as health_data_sources_audit_actions
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_data_sources.crud as health_data_sources_crud
import modules.health.health_data_sources.event_publishers as health_data_sources_event_publishers
import modules.health.health_data_sources.schema as health_data_sources_schema
import modules.health.record_crud as health_record_crud
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)


def _to_ref(source: health_data_sources_schema.HealthDataSourceRead) -> health_data_sources_contracts.DataSourceRef:
    """Return the reference the record packages write with."""
    return health_data_sources_contracts.DataSourceRef(id=source.id, kind=source.kind)


def _find_or_create(
    find: Callable[[], health_data_sources_schema.HealthDataSourceRead | None],
    create: Callable[[], health_data_sources_schema.HealthDataSourceRead],
    db: Session,
) -> tuple[health_data_sources_schema.HealthDataSourceRead, bool]:
    """Return a data source, staging it when the user has none.

    A writer that creates it first, on this replica or another, is not an error: its source is returned. The insert
    runs in a savepoint, so a lost race does not poison the caller's transaction.

    Args:
        find: Reads the data source, or ``None``.
        create: Stages it.
        db: Database session.

    Returns:
        The data source, and whether this call staged it.

    Raises:
        ConflictError: If the data source cannot be created or found.
    """
    existing = find()
    if existing is not None:
        return existing, False
    try:
        with db.begin_nested():
            return create(), True
    except core_exceptions.ConflictError:
        existing = find()
        if existing is None:
            raise
        return existing, False


def ensure_kind_source(
    user_id: uuid.UUID, kind: health_data_sources_constants.DataSourceKind, db: Session
) -> health_data_sources_contracts.DataSourceRef:
    """Return the user's manual or Garmin Connect source, staging it when they have none.

    Args:
        user_id: The data source's owner.
        kind: ``manual`` or ``garmin``.
        db: Database session.

    Returns:
        The data source.

    Raises:
        ValueError: If ``kind`` is ``client``: a user has one such source per API key.
    """
    if kind is health_data_sources_constants.DataSourceKind.CLIENT:
        raise ValueError("A client source is found by its API key, not by its kind")
    source, _ = _find_or_create(
        lambda: health_data_sources_crud.find_kind(user_id, kind, db),
        lambda: health_data_sources_crud.create(user_id, kind, db),
        db,
    )
    return _to_ref(source)


def find_writer_source(
    writer: health_data_sources_contracts.Writer, db: Session
) -> health_data_sources_contracts.DataSourceRef | None:
    """Return the source a request's records belong to.

    Args:
        writer: Who is writing.
        db: Database session.

    Returns:
        The user's manual source for a session; the API key's source, or ``None`` when it never wrote a record.
    """
    if writer.api_key_id is None:
        return ensure_kind_source(writer.user_id, health_data_sources_constants.DataSourceKind.MANUAL, db)
    source = health_data_sources_crud.find_by_api_key(writer.user_id, writer.api_key_id, db)
    return _to_ref(source) if source is not None else None


def ensure_writer_source(
    writer: health_data_sources_contracts.Writer, db: Session
) -> health_data_sources_contracts.DataSourceRef:
    """Return the source a request's records belong to, staging one for an API key that has none.

    Args:
        writer: Who is writing.
        db: Database session.

    Returns:
        The user's manual source for a session, and the API key's own source for a key.
    """
    api_key_id = writer.api_key_id
    if api_key_id is None:
        return ensure_kind_source(writer.user_id, health_data_sources_constants.DataSourceKind.MANUAL, db)
    source, created = _find_or_create(
        lambda: health_data_sources_crud.find_by_api_key(writer.user_id, api_key_id, db),
        lambda: health_data_sources_crud.create(
            writer.user_id, health_data_sources_constants.DataSourceKind.CLIENT, db, api_key_id=api_key_id
        ),
        db,
    )
    if created:
        jasil_audit.stage(
            db,
            health_data_sources_audit_actions.HEALTH_DATA_SOURCE_CREATE,
            target_type="health_data_source",
            target_id=str(source.id),
            target_owner_id=str(writer.user_id),
        )
    return _to_ref(source)


def _order_sources(
    saved: Sequence[uuid.UUID], sources: Sequence[health_data_sources_schema.HealthDataSourceRead]
) -> list[uuid.UUID]:
    """Order a user's sources: the saved ones that still exist first, then the rest in the default order.

    Args:
        saved: The user's saved order.
        sources: Every source of the user, oldest first.

    Returns:
        The id of every source, first wins.
    """
    existing = {source.id for source in sources}
    placed = [source_id for source_id in saved if source_id in existing]
    # The sort is stable, so sources of one kind keep the order they were created in.
    rest = sorted(
        (source for source in sources if source.id not in placed),
        key=lambda source: health_data_sources_constants.DEFAULT_KIND_ORDER.index(source.kind),
    )
    return placed + [source.id for source in rest]


def effective_order(
    user_id: uuid.UUID, metric: health_data_sources_constants.HealthMetric, db: Session
) -> list[uuid.UUID]:
    """Return the order a user's sources are read in for a metric.

    Args:
        user_id: The data sources' owner.
        metric: The metric.
        db: Database session.

    Returns:
        The id of every source of the user, first wins.
    """
    saved = health_data_sources_crud.get_priority(user_id, metric, db)
    return _order_sources(saved.data_source_ids, health_data_sources_crud.list_for_user(user_id, db))


def list_sources(
    user_id: uuid.UUID, page: core_pagination.PageParams, db: Session
) -> core_pagination.Page[health_data_sources_schema.HealthDataSourceRead]:
    """List one page of a user's data sources, oldest first.

    Args:
        user_id: The data sources' owner.
        page: The requested window.
        db: Database session.

    Returns:
        The page of data sources.
    """
    items = health_data_sources_crud.list_for_user(user_id, db, limit=page.num_records, offset=page.offset)
    total = health_data_sources_crud.count_for_user(user_id, db)
    return core_pagination.Page.build(items, total, page.page_number, page.num_records)


def get_source(
    user_id: uuid.UUID, data_source_id: uuid.UUID, db: Session
) -> health_data_sources_schema.HealthDataSourceRead:
    """Return one of a user's data sources.

    Args:
        user_id: The data source's owner.
        data_source_id: The data source.
        db: Database session.

    Returns:
        The data source.

    Raises:
        NotFoundError: If the user has no such data source.
    """
    return health_data_sources_crud.get(user_id, data_source_id, db)


def edit_source(
    user_id: uuid.UUID,
    data_source_id: uuid.UUID,
    changes: health_data_sources_schema.HealthDataSourceUpdate,
    db: Session,
    *,
    if_match: str,
) -> health_data_sources_schema.HealthDataSourceRead:
    """Rename a client source or change the API key that writes with it, and commit.

    An API key writes with one source, so a key another source has moves to this one.

    Args:
        user_id: The data source's owner.
        data_source_id: The data source to change.
        changes: The fields to change.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated data source.

    Raises:
        NotFoundError: If the user has no such data source.
        PreconditionFailedError: If the data source changed since the client read it.
        InvalidInputError: If the source is not a client source, or the API key is not one of the user's.
        ConflictError: If another data source takes the API key at the same time.
    """
    stored = health_data_sources_crud.get(user_id, data_source_id, db)
    core_etag.require_if_match(if_match, stored.version, health_data_sources_crud.SPEC.etag_label)
    if stored.kind is not health_data_sources_constants.DataSourceKind.CLIENT and changes.model_fields_set:
        raise core_exceptions.InvalidInputError("Only the data source of an API key can be changed")
    key_changes = "api_key_id" in changes.model_fields_set and changes.api_key_id != stored.api_key_id
    with core_etag.refuse_stale_write(
        db,
        health_data_sources_crud.SPEC.etag_label,
        lambda: health_record_crud.exists(health_data_sources_crud.SPEC, data_source_id, user_id, db),
        health_data_sources_crud.SPEC.not_found,
    ):
        if key_changes:
            if changes.api_key_id is not None:
                if api_keys_integration.get_api_key_by_id(changes.api_key_id, user_id, db) is None:
                    raise core_exceptions.InvalidInputError("The API key is not one of yours")
                health_data_sources_crud.unbind_api_key(changes.api_key_id, db)
            jasil_audit.stage(
                db,
                health_data_sources_audit_actions.HEALTH_DATA_SOURCE_BIND_KEY,
                target_type="health_data_source",
                target_id=str(data_source_id),
                target_owner_id=str(user_id),
            )
        updated = health_data_sources_crud.edit(user_id, data_source_id, changes, db, if_match=if_match)
        db.commit()
    logger.info(
        "Edited a health data source", extra=core_logger.context(user_id=user_id, data_source_id=data_source_id)
    )
    return updated


def list_priorities(
    user_id: uuid.UUID, page: core_pagination.PageParams, db: Session
) -> core_pagination.Page[health_data_sources_schema.HealthSourcePriorityRead]:
    """List the order of a user's sources for each metric.

    Args:
        user_id: The data sources' owner.
        page: The requested window.
        db: Database session.

    Returns:
        The page of orders, in the order of the metrics.
    """
    sources = health_data_sources_crud.list_for_user(user_id, db)
    priorities = [
        health_data_sources_schema.HealthSourcePriorityRead(
            metric=saved.metric,
            data_source_ids=_order_sources(saved.data_source_ids, sources),
            version=saved.version,
        )
        for saved in health_data_sources_crud.list_priorities(user_id, db)
    ]
    window = priorities[page.offset : page.offset + page.num_records]
    return core_pagination.Page.build(window, len(priorities), page.page_number, page.num_records)


def get_priority(
    user_id: uuid.UUID, metric: health_data_sources_constants.HealthMetric, db: Session
) -> health_data_sources_schema.HealthSourcePriorityRead:
    """Return the order of a user's sources for a metric.

    Args:
        user_id: The data sources' owner.
        metric: The metric.
        db: Database session.

    Returns:
        The order, with every source of the user.
    """
    saved = health_data_sources_crud.get_priority(user_id, metric, db)
    order = _order_sources(saved.data_source_ids, health_data_sources_crud.list_for_user(user_id, db))
    return health_data_sources_schema.HealthSourcePriorityRead(
        metric=metric, data_source_ids=order, version=saved.version
    )


def replace_priority(
    user_id: uuid.UUID,
    metric: health_data_sources_constants.HealthMetric,
    replace: health_data_sources_schema.HealthSourcePriorityReplace,
    db: Session,
    *,
    if_match: str,
) -> health_data_sources_schema.HealthSourcePriorityRead:
    """Save another order of a user's sources for a metric, and commit.

    Args:
        user_id: The data sources' owner.
        metric: The metric.
        replace: The order to save.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The order, with every source of the user.

    Raises:
        PreconditionFailedError: If the order changed since the client read it.
        InvalidInputError: If the order names a source the user does not have.
    """
    saved = health_data_sources_crud.get_priority(user_id, metric, db)
    core_etag.require_if_match(if_match, saved.version, health_data_sources_crud.PRIORITY_LABEL)
    sources = health_data_sources_crud.list_for_user(user_id, db)
    if set(replace.data_source_ids) - {source.id for source in sources}:
        raise core_exceptions.InvalidInputError("The order names a data source that is not one of yours")
    with core_etag.refuse_stale_write(
        db,
        health_data_sources_crud.PRIORITY_LABEL,
        lambda: health_data_sources_crud.priority_exists(user_id, metric, db),
        health_data_sources_crud.PRIORITY_NOT_FOUND,
    ):
        saved = health_data_sources_crud.edit_priority(user_id, metric, replace.data_source_ids, db, if_match=if_match)
        health_data_sources_event_publishers.publish_priority_changed(user_id, metric, db, commit=db.commit)
    logger.info(
        "Changed the order of health data sources", extra=core_logger.context(user_id=user_id, metric=metric.value)
    )
    return health_data_sources_schema.HealthSourcePriorityRead(
        metric=metric, data_source_ids=_order_sources(saved.data_source_ids, sources), version=saved.version
    )


def stage_new_user(user_id: uuid.UUID, db: Session) -> None:
    """Stage a new user's manual source and an empty order per metric.

    Args:
        user_id: The new user.
        db: Database session.
    """
    health_data_sources_crud.create(user_id, health_data_sources_constants.DataSourceKind.MANUAL, db)
    health_data_sources_crud.create_priorities(user_id, db)


def export_profile_records(user_id: uuid.UUID, db: Session) -> list[health_data_sources_schema.ArchivedDataSource]:
    """Return a user's data sources as an archive carries them, without their API keys.

    Args:
        user_id: The data sources' owner.
        db: Database session.

    Returns:
        The data sources, oldest first.
    """
    return [
        health_data_sources_schema.ArchivedDataSource.model_validate(source)
        for source in health_data_sources_crud.list_for_user(user_id, db)
    ]


def restore_profile_records(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> int:
    """Stage the data sources of a profile archive and publish the id each was restored as.

    A manual or Garmin Connect source becomes the user's own source of that kind. A client source the user still has,
    as when an archive is imported into the account it was exported from, is kept; any other becomes a new one without
    an API key.

    Args:
        records: The archived data sources.
        user_id: The importing user.
        ids: The ids restored so far; gains those of the data sources.
        db: Database session.

    Returns:
        The number of data sources restored.
    """
    owned = {source.id for source in health_data_sources_crud.list_for_user(user_id, db)}
    restored = ids.setdefault(health_data_sources_constants.PROFILE_ARCHIVE_KEY, {})
    for record in records:
        try:
            archived = health_data_sources_schema.ArchivedDataSource.model_validate(record)
        except ValidationError:
            logger.warning("Skipped an invalid health data source")
            continue
        if archived.kind is not health_data_sources_constants.DataSourceKind.CLIENT:
            restored[archived.id] = ensure_kind_source(user_id, archived.kind, db).id
        elif archived.id in owned:
            restored[archived.id] = archived.id
        else:
            # The default order goes by age, so a restored source keeps its own.
            restored[archived.id] = health_data_sources_crud.create(
                user_id, archived.kind, db, name=archived.name, created_at=archived.created_at
            ).id
    logger.debug("Imported health data sources", extra=core_logger.context(count=len(restored)))
    return len(restored)


def archived_source_resolver(
    user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> Callable[[uuid.UUID | None, str], health_data_sources_contracts.DataSourceRef | None]:
    """Build the lookup of the source an archived record is restored with.

    Args:
        user_id: The importing user.
        ids: The ids restored so far.
        db: Database session.

    Returns:
        A callable that takes the archived record's data source and its ``source``. It returns the source the first
        was restored as, else the user's source of the kind the second names, which is how an archive without data
        sources is restored. It returns ``None`` for a client record whose data source is not in the archive.
    """
    restored = ids.get(health_data_sources_constants.PROFILE_ARCHIVE_KEY, {})
    owned = {source.id: _to_ref(source) for source in health_data_sources_crud.list_for_user(user_id, db)}
    by_kind: dict[health_data_sources_constants.DataSourceKind, health_data_sources_contracts.DataSourceRef] = {}

    def resolve(archived_id: uuid.UUID | None, source: str) -> health_data_sources_contracts.DataSourceRef | None:
        """Return the source an archived record is restored with, or ``None``."""
        if archived_id is not None and archived_id in restored:
            return owned[restored[archived_id]]
        kind = health_data_sources_constants.DataSourceKind(source)
        if kind is health_data_sources_constants.DataSourceKind.CLIENT:
            return None
        if kind not in by_kind:
            by_kind[kind] = ensure_kind_source(user_id, kind, db)
        return by_kind[kind]

    return resolve
