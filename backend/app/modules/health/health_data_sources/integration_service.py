"""The operations other modules may call on the sources of health data.

The writes stage; the caller owns the unit of work and commits.
"""

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_data_sources.service as health_data_sources_service
import modules.users.users_profile.contracts as users_profile_contracts


def find_writer_source(
    writer: health_data_sources_contracts.Writer, db: Session
) -> health_data_sources_contracts.DataSourceRef | None:
    """Return the source a request's records belong to, or ``None`` for an API key that never wrote one.

    Args:
        writer: Who is writing.
        db: Database session.

    Returns:
        The data source, or ``None``.
    """
    return health_data_sources_service.find_writer_source(writer, db)


def ensure_writer_source(
    writer: health_data_sources_contracts.Writer, db: Session
) -> health_data_sources_contracts.DataSourceRef:
    """Return the source a request's records belong to, staging one for an API key that has none.

    Args:
        writer: Who is writing.
        db: Database session.

    Returns:
        The data source.
    """
    return health_data_sources_service.ensure_writer_source(writer, db)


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
    """
    return health_data_sources_service.ensure_kind_source(user_id, kind, db)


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
    return health_data_sources_service.effective_order(user_id, metric, db)


def archived_source_resolver(
    user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> Callable[[uuid.UUID | None, str], health_data_sources_contracts.DataSourceRef | None]:
    """Build the lookup of the source an archived record is restored with.

    Args:
        user_id: The importing user.
        ids: The ids restored so far.
        db: Database session.

    Returns:
        A callable that takes the archived record's data source and its ``source``, and returns the source to store
        it with, or ``None`` when the archive does not hold it.
    """
    return health_data_sources_service.archived_source_resolver(user_id, ids, db)


def stage_new_user(user_id: uuid.UUID, db: Session) -> None:
    """Stage a new user's manual source and an empty order per metric.

    Args:
        user_id: The new user.
        db: Database session.
    """
    health_data_sources_service.stage_new_user(user_id, db)


def profile_section() -> users_profile_contracts.ProfileRecordsSection:
    """Return the data sources' section of a profile export and import.

    Returns:
        The section, which exports a user's data sources and publishes the id each archived one was restored as.
    """
    return users_profile_contracts.ProfileRecordsSection(
        key=health_data_sources_constants.PROFILE_ARCHIVE_KEY,
        export=health_data_sources_service.export_profile_records,
        restore=health_data_sources_service.restore_profile_records,
    )
