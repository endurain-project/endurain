"""CRUD operations for the sources of health data and their order per metric."""

import uuid
from datetime import datetime

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.orm import Session

import core.database as core_database
import core.etag as core_etag
import core.exceptions as core_exceptions
import modules.health.computation as health_computation
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_data_sources.models as health_data_sources_models
import modules.health.health_data_sources.schema as health_data_sources_schema
import modules.health.record_crud as health_record_crud

SPEC = health_record_crud.RecordSpec(
    model=health_data_sources_models.HealthDataSource,
    read_schema=health_data_sources_schema.HealthDataSourceRead,
    not_found="Health data source not found",
    etag_label="health data source",
    sync_type="health_data_source",
)

#: How a stale ``If-Match`` names an order.
PRIORITY_LABEL = "data source order"
#: The detail of the error for an order the user does not have.
PRIORITY_NOT_FOUND = "Data source order not found"


#: Advisory-lock namespace of adding a client source for a user, kept apart from every other advisory lock.
_CLIENT_SOURCE_LOCK_NAMESPACE = 7312


def _find(
    user_id: uuid.UUID, db: Session, *conditions: ColumnElement[bool]
) -> health_data_sources_schema.HealthDataSourceRead | None:
    """Return the one data source of a user that meets the conditions, or ``None``."""
    model = health_data_sources_models.HealthDataSource
    row = db.execute(select(model).where(model.user_id == user_id, *conditions)).scalar_one_or_none()
    return health_computation.to_read_schema(SPEC.read_schema, row) if row else None


def find_manual(user_id: uuid.UUID, db: Session) -> health_data_sources_schema.HealthDataSourceRead | None:
    """Return the user's manual data source.

    Args:
        user_id: The data source's owner.
        db: Database session.

    Returns:
        The data source, or ``None``.
    """
    model = health_data_sources_models.HealthDataSource
    return _find(user_id, db, model.kind == health_data_sources_constants.DataSourceKind.MANUAL.value)


def find_provider(
    user_id: uuid.UUID, provider: str, db: Session
) -> health_data_sources_schema.HealthDataSourceRead | None:
    """Return the user's data source of a provider.

    Args:
        user_id: The data source's owner.
        provider: The provider's name.
        db: Database session.

    Returns:
        The data source, or ``None``.
    """
    return _find(user_id, db, health_data_sources_models.HealthDataSource.provider == provider)


def find_by_api_key(
    user_id: uuid.UUID, api_key_id: uuid.UUID, origin_app: str | None, db: Session
) -> health_data_sources_schema.HealthDataSourceRead | None:
    """Return the user's data source an API key writes the data of an origin with.

    Args:
        user_id: The data source's owner.
        api_key_id: The API key.
        origin_app: The app the data was read from, or ``None`` for the key's own data.
        db: Database session.

    Returns:
        The data source, or ``None``.
    """
    model = health_data_sources_models.HealthDataSource
    return _find(user_id, db, model.api_key_id == api_key_id, model.origin_app.is_not_distinct_from(origin_app))


def find_by_app(
    user_id: uuid.UUID, app_id: str, origin_app: str | None, db: Session
) -> health_data_sources_schema.HealthDataSourceRead | None:
    """Return the user's data source an app writes the data of an origin with.

    Args:
        user_id: The data source's owner.
        app_id: The app.
        origin_app: The app the data was read from, or ``None`` for the app's own data.
        db: Database session.

    Returns:
        The data source, or ``None``.
    """
    model = health_data_sources_models.HealthDataSource
    return _find(user_id, db, model.app_id == app_id, model.origin_app.is_not_distinct_from(origin_app))


def lock_client_sources(user_id: uuid.UUID, db: Session) -> None:
    """Serialise the writers that add a client source for a user, until the transaction ends.

    Args:
        user_id: The data sources' owner.
        db: Database session.
    """
    core_database.lock_user_scope(_CLIENT_SOURCE_LOCK_NAMESPACE, user_id, db)


def count_client_sources(user_id: uuid.UUID, db: Session) -> int:
    """Count a user's client data sources.

    Args:
        user_id: The data sources' owner.
        db: Database session.

    Returns:
        The number of data sources of apps and API keys.
    """
    model = health_data_sources_models.HealthDataSource
    kind = health_data_sources_constants.DataSourceKind.CLIENT.value
    stmt = select(func.count()).select_from(model).where(model.user_id == user_id, model.kind == kind)
    return db.execute(stmt).scalar_one()


def get(user_id: uuid.UUID, data_source_id: uuid.UUID, db: Session) -> health_data_sources_schema.HealthDataSourceRead:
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
    return health_computation.to_read_schema(
        SPEC.read_schema, health_record_crud.get_owned(SPEC, data_source_id, user_id, db)
    )


def list_for_user(
    user_id: uuid.UUID, db: Session, *, limit: int | None = None, offset: int | None = None
) -> list[health_data_sources_schema.HealthDataSourceRead]:
    """Return a user's data sources, oldest first.

    Args:
        user_id: The data sources' owner.
        db: Database session.
        limit: The most data sources to return; all of them when ``None``.
        offset: How many to skip.

    Returns:
        The data sources, by creation time and id.
    """
    model = health_data_sources_models.HealthDataSource
    stmt = (
        select(model).where(model.user_id == user_id).order_by(model.created_at, model.id).limit(limit).offset(offset)
    )
    return health_computation.to_read_schemas(SPEC.read_schema, db.execute(stmt).scalars().all())


def count_for_user(user_id: uuid.UUID, db: Session) -> int:
    """Count a user's data sources.

    Args:
        user_id: The data sources' owner.
        db: Database session.

    Returns:
        The number of data sources.
    """
    model = health_data_sources_models.HealthDataSource
    return db.execute(select(func.count()).select_from(model).where(model.user_id == user_id)).scalar_one()


def create(
    user_id: uuid.UUID,
    kind: health_data_sources_constants.DataSourceKind,
    db: Session,
    *,
    provider: str | None = None,
    api_key_id: uuid.UUID | None = None,
    app_id: str | None = None,
    app_name: str | None = None,
    origin: health_data_sources_contracts.Origin | None = None,
    name: str | None = None,
    created_at: datetime | None = None,
) -> health_data_sources_schema.HealthDataSourceRead:
    """Stage a new data source for a user.

    Args:
        user_id: The data source's owner.
        kind: Who writes with it.
        db: Database session.
        provider: The provider whose sync writes with a provider source.
        api_key_id: The API key a client source writes with.
        app_id: The app a client source belongs to.
        app_name: The name of that app, or of the API key.
        origin: The app a client source's data was read from.
        name: The user's label of a client source.
        created_at: When the source was created, for a restored one; now when ``None``.

    Returns:
        The staged data source.

    Raises:
        ConflictError: If the user already has a data source of that writer.
    """
    row = health_data_sources_models.HealthDataSource(
        user_id=user_id,
        kind=kind.value,
        provider=provider,
        api_key_id=api_key_id,
        app_id=app_id,
        app_name=app_name,
        origin_app=origin.app if origin else None,
        origin_name=origin.name if origin else None,
        name=name,
    )
    if created_at is not None:
        row.created_at = created_at
    return health_record_crud.add(SPEC, row, db, conflict="This health data source already exists")


def edit(
    user_id: uuid.UUID,
    data_source_id: uuid.UUID,
    changes: health_data_sources_schema.HealthDataSourceUpdate,
    db: Session,
    *,
    if_match: str,
) -> health_data_sources_schema.HealthDataSourceRead:
    """Stage an update to a user's data source.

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
        PreconditionFailedError: When ``if_match`` does not name the row's version.
        ConflictError: If another data source has the API key.
    """
    return health_record_crud.edit(
        SPEC,
        data_source_id,
        user_id,
        changes,
        db,
        if_match=if_match,
        conflict="Another health data source already has this API key",
    )


def unbind_api_key(api_key_id: uuid.UUID, origin_app: str | None, db: Session) -> None:
    """Stage the removal of an API key from the data source that has it for an origin.

    Args:
        api_key_id: The API key.
        origin_app: The app the source's data was read from, or ``None`` for the key's own data.
        db: Database session.
    """
    model = health_data_sources_models.HealthDataSource
    db.execute(
        update(model)
        .where(model.api_key_id == api_key_id, model.origin_app.is_not_distinct_from(origin_app))
        .values(api_key_id=None, version=model.version + 1)
    )


def _get_priority_row(
    user_id: uuid.UUID, metric: health_data_sources_constants.HealthMetric, db: Session
) -> health_data_sources_models.HealthSourcePriority:
    """Load a user's order for a metric.

    Args:
        user_id: The order's owner.
        metric: The metric the order applies to.
        db: Database session.

    Returns:
        The ORM row.

    Raises:
        NotFoundError: If the user has no order for the metric.
    """
    model = health_data_sources_models.HealthSourcePriority
    row = db.execute(select(model).where(model.user_id == user_id, model.metric == metric.value)).scalar_one_or_none()
    if row is None:
        raise core_exceptions.NotFoundError(PRIORITY_NOT_FOUND)
    return row


def _to_saved_priority(
    row: health_data_sources_models.HealthSourcePriority,
) -> health_data_sources_contracts.SavedPriority:
    """Convert an order's row into the contract the service reads."""
    return health_data_sources_contracts.SavedPriority(
        metric=health_data_sources_constants.HealthMetric(row.metric),
        data_source_ids=tuple(row.data_source_ids),
        version=row.version,
    )


def get_priority(
    user_id: uuid.UUID, metric: health_data_sources_constants.HealthMetric, db: Session
) -> health_data_sources_contracts.SavedPriority:
    """Return a user's saved order for a metric.

    Args:
        user_id: The order's owner.
        metric: The metric the order applies to.
        db: Database session.

    Returns:
        The saved order.

    Raises:
        NotFoundError: If the user has no order for the metric.
    """
    return _to_saved_priority(_get_priority_row(user_id, metric, db))


def list_priorities(user_id: uuid.UUID, db: Session) -> list[health_data_sources_contracts.SavedPriority]:
    """Return a user's saved orders, in the order of the metrics.

    Args:
        user_id: The orders' owner.
        db: Database session.

    Returns:
        One saved order per metric.
    """
    model = health_data_sources_models.HealthSourcePriority
    saved = [_to_saved_priority(row) for row in db.execute(select(model).where(model.user_id == user_id)).scalars()]
    metrics = list(health_data_sources_constants.HealthMetric)
    return sorted(saved, key=lambda priority: metrics.index(priority.metric))


def create_priorities(user_id: uuid.UUID, db: Session) -> None:
    """Stage an empty order per metric for a user.

    Args:
        user_id: The orders' owner.
        db: Database session.
    """
    db.add_all(
        health_data_sources_models.HealthSourcePriority(user_id=user_id, metric=metric.value)
        for metric in health_data_sources_constants.HealthMetric
    )
    db.flush()


def edit_priority(
    user_id: uuid.UUID,
    metric: health_data_sources_constants.HealthMetric,
    data_source_ids: list[uuid.UUID],
    db: Session,
    *,
    if_match: str,
) -> health_data_sources_contracts.SavedPriority:
    """Stage another order for a metric.

    Args:
        user_id: The order's owner.
        metric: The metric the order applies to.
        data_source_ids: The order to save.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The saved order.

    Raises:
        NotFoundError: If the user has no order for the metric.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    row = _get_priority_row(user_id, metric, db)
    core_etag.require_if_match(if_match, row.version, PRIORITY_LABEL)
    if row.data_source_ids != data_source_ids:
        row.data_source_ids = data_source_ids
    db.flush()
    return _to_saved_priority(row)


def priority_exists(user_id: uuid.UUID, metric: health_data_sources_constants.HealthMetric, db: Session) -> bool:
    """Report whether a user has an order for a metric.

    Args:
        user_id: The order's owner.
        metric: The metric the order applies to.
        db: Database session.

    Returns:
        True when the user has one.
    """
    model = health_data_sources_models.HealthSourcePriority
    stmt = select(select(model.id).where(model.user_id == user_id, model.metric == metric.value).exists())
    return bool(db.execute(stmt).scalar())
