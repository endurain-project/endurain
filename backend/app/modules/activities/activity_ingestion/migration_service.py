"""The ingestion operations the data migrations that read the retained files need, and nothing else.

Imported only by ``app/migrations``. Each write is a wrapper that owns its commit, which CRUD never performs.
"""

import uuid

import jasil.providers as platform_providers

import core.database as core_database
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_ingestion.reprocess_service as activity_ingestion_reprocess_service
import modules.activities.computation as activities_computation

ReprocessOutcome = activity_ingestion_reprocess_service.ReprocessOutcome


def reprocess_activity(
    activity_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> ReprocessOutcome:
    """Recompute one activity from its retained file and write it over the stored values.

    Opens its own short sessions, so none is held while the file is read or parsed, and commits the activity (a
    multisport activity with its legs) in one transaction. It publishes no event. An activity with no retained file, no
    session that starts where it does, or an unreadable file keeps its values.

    Args:
        activity_id: The activity to reprocess.
        storage: The blob-storage provider the source file is retained in.
        isolation: The isolation provider the file is parsed on.

    Returns:
        What was done.
    """
    return activity_ingestion_reprocess_service.reprocess_activity(activity_id, storage, isolation)


def count_activities_to_reprocess() -> int:
    """Count the activities the reprocess has not visited yet: those below the current analysis version, legs included.

    Returns:
        How many are left.
    """
    with core_database.SessionLocal() as db:
        return activity_integration.count_below_analysis_version(activities_computation.ANALYSIS_VERSION, db)


def list_activities_to_reprocess(limit: int) -> list[uuid.UUID]:
    """Return the activities the reprocess has not visited yet, in id order, the legs of multisport activities last.

    These are the activities below the current analysis version, a leg of a multisport activity included: a leg with
    a file of its own is reprocessed from it, and any other has none, so it is stamped. The legs come last because
    their multisport activity is reprocessed with them, and only while none of them is stamped.

    Args:
        limit: The most ids to return.

    Returns:
        Up to ``limit`` activity ids; empty when every activity is at the current analysis version.
    """
    with core_database.SessionLocal() as db:
        return activity_integration.list_ids_below_analysis_version(activities_computation.ANALYSIS_VERSION, limit, db)


def get_file_id(activity_id: uuid.UUID) -> uuid.UUID | None:
    """Return the retained file row an activity references.

    Args:
        activity_id: The activity.

    Returns:
        The row's id, ``None`` when it references none.
    """
    with core_database.SessionLocal() as db:
        return activity_integration.get_file_ids([activity_id], db).get(activity_id)


def mark_reprocess_visited(activity_id: uuid.UUID, file_id: uuid.UUID | None) -> None:
    """Stamp the current analysis version on an activity the reprocess did not rewrite.

    Without it the walk would list the activity again. A write that leaves ``version`` and ``updated_at`` alone and
    commits its own transaction.

    Args:
        activity_id: The activity to stamp.
        file_id: The file row it referenced when visited; one that references another is left to be visited again.
    """
    with core_database.SessionLocal() as db:
        activity_integration.stamp_analysis_version(activity_id, activities_computation.ANALYSIS_VERSION, file_id, db)
        db.commit()


def count_activities_without_heart_rate_source_after(after: uuid.UUID | None) -> int:
    """Count the activities that reference a retained file and have no heart-rate source, in id order after a position.

    Args:
        after: Count the activities after this id; ``None`` from the first.

    Returns:
        How many there are.
    """
    with core_database.SessionLocal() as db:
        return activity_integration.count_without_heart_rate_source_after(after, db)


def list_activities_without_heart_rate_source_after(after: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    """List the activities that reference a retained file and have no heart-rate source, in id order after a position.

    Args:
        after: List the activities after this id; ``None`` from the first.
        limit: The most ids to return.

    Returns:
        Up to ``limit`` activity ids.
    """
    with core_database.SessionLocal() as db:
        return activity_integration.list_ids_without_heart_rate_source_after(after, limit, db)


def fill_heart_rate_source(
    activity_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> bool:
    """Store the heart-rate source an activity's retained file names, on it and its legs without a file of their own.

    Opens its own short sessions, so none is held while the file is read or parsed, and commits one transaction. It
    publishes no event.

    Args:
        activity_id: The activity that references the file.
        storage: The blob-storage provider the file is retained in.
        isolation: The isolation provider the file is parsed on.

    Returns:
        ``True`` when an activity took the source, ``False`` when there was nothing to write.

    Raises:
        OriginalFileMissingError: When the file's bytes are gone from storage.
        ServiceUnavailableError: When the parse could not run, which says nothing of the file.
        DomainError: When the file cannot be parsed.
    """
    return activity_ingestion_reprocess_service.fill_heart_rate_source(activity_id, storage, isolation)


def count_lap_swims_without_lengths_after(after: uuid.UUID | None) -> int:
    """Count the activities whose retained file is that of a lap swim, theirs or a leg's, not read yet.

    Args:
        after: Count the activities after this id; ``None`` from the first.

    Returns:
        How many there are.
    """
    with core_database.SessionLocal() as db:
        return activity_integration.count_lap_swims_without_lengths_after(after, db)


def list_lap_swims_without_lengths_after(after: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    """List the activities whose retained file is that of a lap swim, theirs or a leg's, not read yet, in id order.

    Args:
        after: List the activities after this id; ``None`` from the first.
        limit: The most ids to return.

    Returns:
        Up to ``limit`` activity ids.
    """
    with core_database.SessionLocal() as db:
        return activity_integration.list_ids_of_lap_swims_without_lengths_after(after, limit, db)


def fill_swim_lengths(
    activity_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> bool:
    """Store the pool lengths an activity's retained file records, on it or its legs without a file of their own.

    Opens its own short sessions, so none is held while the file is read or parsed, and commits one transaction. It
    publishes no event.

    Args:
        activity_id: The activity that references the file.
        storage: The blob-storage provider the file is retained in.
        isolation: The isolation provider the file is parsed on.

    Returns:
        ``True`` when a swim took its lengths, ``False`` when there was nothing to write.

    Raises:
        OriginalFileMissingError: When the file's bytes are gone from storage.
        ServiceUnavailableError: When the parse could not run, which says nothing of the file.
        DomainError: When the file cannot be parsed.
    """
    return activity_ingestion_reprocess_service.fill_swim_lengths(activity_id, storage, isolation)


def count_workout_files_after(after: uuid.UUID | None) -> int:
    """Count the activities whose retained file is that of a workout, theirs or a leg's, in id order after a position.

    Args:
        after: Count the activities after this id; ``None`` from the first.

    Returns:
        How many there are.
    """
    with core_database.SessionLocal() as db:
        return activity_integration.count_workout_files_after(after, db)


def list_activities_with_workout_file_after(after: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    """List the activities whose retained file is that of a workout, theirs or a leg's, in id order after a position.

    Args:
        after: List the activities after this id; ``None`` from the first.
        limit: The most ids to return.

    Returns:
        Up to ``limit`` activity ids.
    """
    with core_database.SessionLocal() as db:
        return activity_integration.list_ids_with_workout_file_after(after, limit, db)


def correct_workout_types(
    activity_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> bool:
    """Give an activity stored as a workout the type its retained file names, and store its climbs.

    Opens its own short sessions, so none is held while the file is read or parsed, and commits one transaction. It
    publishes the events an edit of the type does.

    Args:
        activity_id: The activity that references the file.
        storage: The blob-storage provider the file is retained in.
        isolation: The isolation provider the file is parsed on.

    Returns:
        ``True`` when an activity took a type, ``False`` when there was nothing to write.

    Raises:
        OriginalFileMissingError: When the file's bytes are gone from storage.
        ServiceUnavailableError: When the parse could not run, which says nothing of the file.
        DomainError: When the file cannot be parsed.
    """
    return activity_ingestion_reprocess_service.correct_workout_types(activity_id, storage, isolation)
