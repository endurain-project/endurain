"""Typed contribution contracts for activity ingestion and profile transfer.

Also holds the two factories for the children that are plain rows hanging off one
activity (laps, sets, workout steps). They differ only in the CRUD write, the
archive names and how one archived record becomes a stored row; the parent-id
guard and the re-keying filter live here once.
"""

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Protocol

from pydantic import BaseModel, TypeAdapter
from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
import modules.users.users_profile.contracts as users_profile_contracts


class PersistActivityComponent(Protocol):
    """Stage one parsed component for a newly created activity.

    The caller owns the transaction: ingestion commits the activity, its
    components and the outbox row together.
    """

    def __call__(
        self,
        data: object,
        activity: activity_schema.ActivityRead,
        db: Session,
    ) -> None:
        """Stage the component for a newly created activity.

        Args:
            data: The parsed component payload, which the contributor checks is the shape it stores.
            activity: The newly created activity.
            db: Database session.
        """


class ClearActivityComponent(Protocol):
    """Stage the removal of one component of an activity, so a reprocess can store it again.

    The caller owns the transaction.
    """

    def __call__(self, activity_id: uuid.UUID, db: Session) -> None:
        """Stage the removal of every row of the component the activity has.

        Args:
            activity_id: ID of the activity.
            db: Database session.
        """


class ExportActivityRecords(Protocol):
    """Export profile records scoped to activity identifiers."""

    def __call__(self, activity_ids: list[uuid.UUID], db: Session) -> Sequence[BaseModel]:
        """Return the records for the given activities.

        Args:
            activity_ids: IDs of the activities to export.
            db: Database session.

        Returns:
            The records to export.
        """


class RestoreActivityRecords(Protocol):
    """Restore profile records for one remapped activity."""

    def __call__(
        self,
        records: list[dict[str, Any]],
        original_activity_id: uuid.UUID,
        new_activity: activity_schema.ActivityRead,
        db: Session,
    ) -> int:
        """Restore the records onto a remapped activity.

        Args:
            records: Profile records to restore.
            original_activity_id: The activity's archive-local key (its UUID in the archive).
            new_activity: The activity the records are restored onto.
            db: Database session.

        Returns:
            The number of records restored.
        """


class ThumbnailUrlResolver(Protocol):
    """Resolve an activity's stored thumbnail key to a servable URL."""

    def __call__(self, key: str | None, activity_id: uuid.UUID, *, rendered_at: datetime | None = None) -> str | None:
        """Return the servable URL for a thumbnail key.

        Args:
            key: The stored thumbnail key, or None.
            activity_id: ID of the activity.
            rendered_at: When the current render was stored, carried as the ``v``
                cache-buster so a replaced render changes the URL. None omits it.

        Returns:
            The URL, or None when there is no thumbnail.
        """


class ActivityMediaResolver(Protocol):
    """Resolve the media of several activities to their client-facing read models."""

    def __call__(
        self, activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID | None, db: Session
    ) -> Mapping[uuid.UUID, Sequence[activity_schema.ActivityMediaEmbedded]]:
        """Return the media of the given activities in one query.

        Args:
            activities: The activities, which the requester may read.
            requester_user_id: The authenticated caller, or ``None`` for an anonymous viewer.
            db: Database session.

        Returns:
            The media the requester may see keyed by activity ID; an activity without any has no entry.
        """


class ActivityRecordsResolver(Protocol):
    """Resolve the places several activities took in their owner's records, for one viewer."""

    def __call__(
        self, activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID, db: Session
    ) -> Mapping[uuid.UUID, list[activity_schema.ActivityRecordEmbedded]]:
        """Return the places of the given activities in a constant number of queries.

        Args:
            activities: The activities the requester may read.
            requester_user_id: The authenticated caller.
            db: Database session.

        Returns:
            The places keyed by activity ID, best first; an activity that took none has no entry.
        """


class ActivityCompletedGoalsResolver(Protocol):
    """Resolve the goals of their owner several activities completed, for one viewer."""

    def __call__(
        self, activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID, db: Session
    ) -> Mapping[uuid.UUID, list[activity_schema.ActivityCompletedGoalEmbedded]]:
        """Return the goals the given activities completed in a constant number of queries.

        Args:
            activities: The activities the requester may read.
            requester_user_id: The authenticated caller.
            db: Database session.

        Returns:
            The goals keyed by activity ID, longest period first; an activity that completed none has no entry.
        """


class ActivitySocialResolver(Protocol):
    """Resolve the likes and comment summary of several activities for one viewer."""

    def __call__(
        self, activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID, db: Session
    ) -> Mapping[uuid.UUID, activity_schema.ActivitySocialSummary]:
        """Return the social summary of the given activities in a constant number of queries.

        Args:
            activities: The activities the requester may read; the owners decide who may list the likers.
            requester_user_id: The authenticated caller.
            db: Database session.

        Returns:
            The summary keyed by activity ID, with an entry for every activity passed.
        """


class AbsorbedStager(Protocol):
    """Stage what a package keeps on activities that another activity just absorbed.

    The caller owns the transaction: the regroup or merge that absorbed them commits both together.
    """

    def __call__(self, absorbed_ids: Collection[uuid.UUID], into_id: uuid.UUID, db: Session) -> None:
        """Stage the package's rows of the absorbed activities onto the activity that absorbed them.

        Args:
            absorbed_ids: The activities that became legs of ``into_id``, or are deleted by a merge into it; they and
                ``into_id`` share one owner.
            into_id: The surviving activity.
            db: Database session.
        """


@dataclass(frozen=True, kw_only=True)
class AbsorbedStagers:
    """The stagers composition installs for activities another activity absorbs.

    Attributes:
        interactions: Moves the likes and comments onto the surviving activity.
        interaction_notifications: Repoints the like and comment notifications to the surviving activity.
    """

    interactions: AbsorbedStager
    interaction_notifications: AbsorbedStager


@dataclass(frozen=True, slots=True)
class CalorieEstimate:
    """The calories an activity would receive and the method that gave them."""

    calories: int
    method: activity_constants.CaloriesMethod


class CalorieEstimator(Protocol):
    """Estimate calories for activity values without writing them."""

    def __call__(
        self,
        user_id: uuid.UUID,
        *,
        activity_type: activity_constants.ActivityType,
        active_seconds: float | None,
        average_power: int | None,
        average_hr: int | None,
        local_date: date,
        db: Session,
    ) -> CalorieEstimate | None:
        """Return the estimate, or None when no method applies or the owner is gone."""


class CalorieStager(Protocol):
    """Stage an activity's calorie settlement in the caller's transaction."""

    def __call__(self, activity_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> None:
        """Stage the activity's estimate."""


@dataclass(frozen=True, slots=True)
class CalorieOperations:
    """The calorie operations installed by application composition."""

    estimate: CalorieEstimator
    stage: CalorieStager


class RetainedStartOffsets(Protocol):
    """Resolve the recording-relative offset of each trimmed activity's first retained sample."""

    def __call__(self, activity_ids: list[uuid.UUID], db: Session) -> Mapping[uuid.UUID, int]:
        """Return the first retained offset by activity ID; untrimmed or sample-free activities are absent.

        Args:
            activity_ids: IDs of the activities to resolve.
            db: Database session.

        Returns:
            The first retained sample offsets in milliseconds.
        """


class ExerciseCatalogue(Protocol):
    """Name the exercise codes a workout step or set carries."""

    def category_key(self, code: int) -> str | None:
        """Return the canonical key of an exercise category.

        Args:
            code: The exercise category code.

        Returns:
            The key, or None when the code is unknown.
        """

    def exercise_key(self, category: int, code: int) -> str | None:
        """Return the canonical key of an exercise within its category.

        Args:
            category: The exercise category code.
            code: The exercise code, whose meaning depends on the category.

        Returns:
            The key, or None when the category or the code is unknown.
        """


@dataclass(frozen=True, slots=True)
class ActivityIngestionContributor:
    """Package contribution for one parsed activity component."""

    key: str
    persist: PersistActivityComponent
    clear: ClearActivityComponent


@dataclass(frozen=True, slots=True)
class ProfileActivityContributor:
    """Package contribution for activity-scoped profile JSON records."""

    key: str
    archive_path: str
    count_key: str
    split: bool
    export: ExportActivityRecords
    restore: RestoreActivityRecords


class StoreChildRecords[R](Protocol):
    """Stage rows of type ``R`` for one activity through the child package's CRUD."""

    def __call__(self, records: R, activity_id: uuid.UUID, db: Session, /) -> None:
        """Stage the rows for the activity.

        Args:
            records: The parsed or restored rows.
            activity_id: ID of the parent activity.
            db: Database session.
        """


class ParseChildRecord[R](Protocol):
    """Turn one archived profile record into a row of type ``R``."""

    def __call__(self, record: dict[str, Any], activity_id: uuid.UUID, /) -> R:
        """Validate one archived record for a restored activity.

        Args:
            record: The archived record, without its ``id``.
            activity_id: ID of the activity the record is restored onto.

        Returns:
            The value to hand to the store.
        """


def child_ingestion_contributor[R](
    *,
    key: str,
    payload: TypeAdapter[R],
    store: StoreChildRecords[R],
    clear: ClearActivityComponent,
) -> ActivityIngestionContributor:
    """Build the ingestion contribution for a plain child collection.

    Args:
        key: The parsed component key the contribution persists.
        payload: The shape of the parsed rows ``store`` takes.
        store: Stages the parsed rows for an activity.
        clear: Stages the removal of the activity's rows.

    Returns:
        The contributor.
    """

    def persist(data: object, activity: activity_schema.ActivityRead, db: Session) -> None:
        """Stage the parsed rows for the stored activity.

        Args:
            data: The parsed component rows.
            activity: The stored activity they belong to.
            db: Database session.

        Raises:
            ValidationError: When the parser handed rows of another shape, before anything is staged.
        """
        store(payload.validate_python(data), activity.id, db)

    return ActivityIngestionContributor(key=key, persist=persist, clear=clear)


def child_profile_contributor[R](
    *,
    key: str,
    archive_path: str,
    count_key: str,
    split: bool,
    export: ExportActivityRecords,
    store: StoreChildRecords[list[R]],
    parse_record: ParseChildRecord[R],
) -> ProfileActivityContributor:
    """Build the profile contribution for a plain child collection.

    Restoring keeps only the records that belonged to the original activity,
    drops their archived ``id`` and re-keys them onto the restored activity,
    without mutating the archive's records.

    Args:
        key: The contribution key.
        archive_path: The member of the profile archive that holds the records.
        count_key: The key the restored count is reported under.
        split: Whether the records are large: exported one activity at a time and stored in parts.
        export: Reads the rows for the given activities.
        store: Stages the restored rows for an activity.
        parse_record: Validates one archived record for the restored activity.

    Returns:
        The contributor.
    """

    def restore(
        records: list[dict[str, Any]],
        original_activity_id: uuid.UUID,
        new_activity: activity_schema.ActivityRead,
        db: Session,
    ) -> int:
        """Re-key the archived records of the original activity onto the restored one and stage them.

        Args:
            records: The archived records of the whole profile.
            original_activity_id: The archive-local key of the activity id the records were exported under.
            new_activity: The restored activity.
            db: Database session.

        Returns:
            The number of records restored.
        """
        restored: list[R] = []
        for record in records:
            if users_profile_contracts.archived_id(record.get("activity_id")) != original_activity_id:
                continue
            data = dict(record)
            data.pop("id", None)
            restored.append(parse_record(data, new_activity.id))
        if restored:
            store(restored, new_activity.id, db)
        return len(restored)

    return ProfileActivityContributor(
        key=key,
        archive_path=archive_path,
        count_key=count_key,
        split=split,
        export=export,
        restore=restore,
    )
