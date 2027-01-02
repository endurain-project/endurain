"""Process-local registry for installed activity package contributors."""

import uuid
from collections.abc import Collection, Mapping, Sequence
from datetime import date, datetime

from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
import modules.activities.contributors as activities_contributors

_activity_ingestion: dict[str, activities_contributors.ActivityIngestionContributor] = {}
_profile_activity: dict[str, activities_contributors.ProfileActivityContributor] = {}
_profile_installed = False
_thumbnail_url_resolver: activities_contributors.ThumbnailUrlResolver | None = None
_media_resolver: activities_contributors.ActivityMediaResolver | None = None
_social_resolver: activities_contributors.ActivitySocialResolver | None = None
_records_resolver: activities_contributors.ActivityRecordsResolver | None = None
_completed_goals_resolver: activities_contributors.ActivityCompletedGoalsResolver | None = None
_absorbed_stagers: activities_contributors.AbsorbedStagers | None = None
_exercise_catalogue: activities_contributors.ExerciseCatalogue | None = None
_calorie_operations: activities_contributors.CalorieOperations | None = None
_retained_start_offsets: activities_contributors.RetainedStartOffsets | None = None


def register_activity_ingestion(contributor: activities_contributors.ActivityIngestionContributor) -> None:
    """Register or replace an activity-ingestion contributor by key.

    Args:
        contributor: The contributor to register.
    """
    _activity_ingestion[contributor.key] = contributor


def register_profile_activity(contributor: activities_contributors.ProfileActivityContributor) -> None:
    """Register or replace an activity-scoped profile contributor by key.

    Args:
        contributor: The contributor to register.
    """
    _profile_activity[contributor.key] = contributor


def mark_profile_installed() -> None:
    """Record that composition has registered the profile contributors, so reading them may answer."""
    global _profile_installed
    _profile_installed = True


def _require_profile_installed() -> None:
    """Refuse a profile read before composition has installed the contributors.

    Raises:
        RuntimeError: If composition has not installed them, so a missing registration fails the export or import
            instead of leaving the activity sections out of the archive.
    """
    if not _profile_installed:
        raise RuntimeError(
            "The activity profile contributors are not installed; call "
            "module_registry.configure_activity_contributors()"
        )


def activity_ingestion_contributors() -> tuple[activities_contributors.ActivityIngestionContributor, ...]:
    """Return activity-ingestion contributors in registration order.

    Returns:
        Activity-ingestion contributors in registration order.
    """
    return tuple(_activity_ingestion.values())


def profile_activity_contributors() -> tuple[activities_contributors.ProfileActivityContributor, ...]:
    """Return activity-scoped profile contributors in registration order.

    Returns:
        Activity-scoped profile contributors in registration order.

    Raises:
        RuntimeError: If composition has not installed them.
    """
    _require_profile_installed()
    return tuple(_profile_activity.values())


def get_activity_ingestion_contributor(
    key: str,
) -> activities_contributors.ActivityIngestionContributor | None:
    """Return the activity-ingestion contributor registered for a key.

    Args:
        key: The contributor key.

    Returns:
        The contributor, or None when none is registered.
    """
    return _activity_ingestion.get(key)


def register_thumbnail_url_resolver(resolver: activities_contributors.ThumbnailUrlResolver) -> None:
    """Install the resolver that turns a stored thumbnail key into a servable URL.

    Args:
        resolver: Callable resolving a stored key and activity ID to a URL.
    """
    global _thumbnail_url_resolver
    _thumbnail_url_resolver = resolver


def resolve_thumbnail_url(
    key: str | None, activity_id: uuid.UUID, *, rendered_at: datetime | None = None
) -> str | None:
    """Return the servable URL for an activity's stored thumbnail key.

    The seam that keeps the root ``activity`` package from importing
    ``activity_thumbnail``. Returning an activity to a client has to turn the
    stored key into a URL, but the thumbnail subsystem derives its work *from* the activity
    row, so the root cannot import it without a cycle. The root states the
    question; whichever package can answer it registers itself at composition
    time.

    Args:
        key: The stored thumbnail key, or ``None``.
        activity_id: The owning activity, bound into the signed URL.
        rendered_at: When the current render was stored, carried as the ``v``
            cache-buster so a replaced render changes the URL. ``None`` omits it.

    Returns:
        The servable URL, or ``None`` when there is no key or no installed
        thumbnail subsystem to address it.
    """
    if _thumbnail_url_resolver is None:
        return None
    return _thumbnail_url_resolver(key, activity_id, rendered_at=rendered_at)


def register_media_resolver(resolver: activities_contributors.ActivityMediaResolver) -> None:
    """Install the resolver that reads the media of several activities at once.

    Args:
        resolver: Callable resolving activities to the media a viewer may see.
    """
    global _media_resolver
    _media_resolver = resolver


def resolve_media(
    activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID | None, db: Session
) -> Mapping[uuid.UUID, Sequence[activity_schema.ActivityMediaEmbedded]]:
    """Return the media of several activities a viewer may see, in one batch.

    The seam that keeps the root ``activity`` package from importing
    ``activity_media``, which itself asks the root who may read an activity.

    Args:
        activities: The activities, which the requester may read.
        requester_user_id: The authenticated caller, or ``None`` for an anonymous viewer.
        db: Database session.

    Returns:
        The media keyed by activity ID, empty when there are no activities or no installed
        media subsystem.
    """
    if _media_resolver is None or not activities:
        return {}
    return _media_resolver(activities, requester_user_id, db)


def register_social_resolver(resolver: activities_contributors.ActivitySocialResolver) -> None:
    """Install the resolver that reads the likes and comment summary of several activities at once.

    Args:
        resolver: Callable resolving activities and a viewer to their social summaries.
    """
    global _social_resolver
    _social_resolver = resolver


def resolve_social(
    activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID, db: Session
) -> Mapping[uuid.UUID, activity_schema.ActivitySocialSummary]:
    """Return the social summary of several activities in one batch.

    The seam that keeps the root ``activity`` package from importing ``activity_social``, which itself asks the
    root whether an activity is readable.

    Args:
        activities: The activities the requester may read.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The summary keyed by activity ID, empty when there are no activities or no installed social subsystem.
    """
    if _social_resolver is None or not activities:
        return {}
    return _social_resolver(activities, requester_user_id, db)


def register_records_resolver(resolver: activities_contributors.ActivityRecordsResolver) -> None:
    """Install the resolver that reads the places several activities took in their owner's records.

    Args:
        resolver: Callable resolving activities and a viewer to the places.
    """
    global _records_resolver
    _records_resolver = resolver


def resolve_records(
    activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID, db: Session
) -> Mapping[uuid.UUID, list[activity_schema.ActivityRecordEmbedded]]:
    """Return the places several activities took in their owner's records in one batch.

    The seam that keeps the root ``activity`` package from importing ``activity_best_efforts``, which itself asks the
    root which activities count.

    Args:
        activities: The activities the requester may read.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The places keyed by activity ID, best first, without an entry for an activity that took none; empty when there
        are no activities or no installed best efforts subsystem.
    """
    if _records_resolver is None or not activities:
        return {}
    return _records_resolver(activities, requester_user_id, db)


def register_completed_goals_resolver(resolver: activities_contributors.ActivityCompletedGoalsResolver) -> None:
    """Install the resolver that reads the goals of their owner several activities completed.

    Args:
        resolver: Callable resolving activities and a viewer to the goals.
    """
    global _completed_goals_resolver
    _completed_goals_resolver = resolver


def resolve_completed_goals(
    activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID, db: Session
) -> Mapping[uuid.UUID, list[activity_schema.ActivityCompletedGoalEmbedded]]:
    """Return the goals of their owner several activities completed in one batch.

    The seam that keeps the root ``activity`` package from importing the goals' behaviour, which itself asks the root
    what the activities add up to.

    Args:
        activities: The activities the requester may read.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The goals keyed by activity ID, longest period first, without an entry for an activity that completed none;
        empty when there are no activities or no installed goals subsystem.
    """
    if _completed_goals_resolver is None or not activities:
        return {}
    return _completed_goals_resolver(activities, requester_user_id, db)


def register_absorbed_stagers(stagers: activities_contributors.AbsorbedStagers) -> None:
    """Install what a regroup or a merge stages for the activities it absorbs into another.

    Args:
        stagers: Callables staging the likes, comments and their notifications of the absorbed activities onto the
            surviving one.
    """
    global _absorbed_stagers
    _absorbed_stagers = stagers


def stage_absorbed(absorbed_ids: Collection[uuid.UUID], into_id: uuid.UUID, db: Session) -> None:
    """Stage, in the caller's transaction, what the installed stagers move from absorbed activities onto the survivor.

    The seam that keeps the root ``activity`` package from importing ``activity_social`` and ``notifications``;
    ``activity_social`` itself asks the root whether an activity is readable. Likes and comments are only read on the
    activity the feed and the activity page show, so they follow an activity that becomes a leg of a multisport
    activity or is merged into another, and so do the notifications that name it.

    Args:
        absorbed_ids: The activities that became legs of ``into_id`` or are deleted by a merge into it.
        into_id: The surviving activity; it and the absorbed ones share one owner.
        db: Database session; the caller commits.

    Raises:
        RuntimeError: If composition has not installed the stagers, so a missing registration fails the regroup or
            merge instead of leaving the likes and comments on activities no route reads, or deleting them.
    """
    if _absorbed_stagers is None:
        raise RuntimeError(
            "The activity absorbed stagers are not installed; call module_registry.configure_activity_contributors()"
        )
    _absorbed_stagers.interactions(absorbed_ids, into_id, db)
    _absorbed_stagers.interaction_notifications(absorbed_ids, into_id, db)


def register_exercise_catalogue(catalogue: activities_contributors.ExerciseCatalogue) -> None:
    """Install the catalogue that names the exercise codes of workout steps and sets.

    Args:
        catalogue: The catalogue.
    """
    global _exercise_catalogue
    _exercise_catalogue = catalogue


def resolve_exercise_category_key(category: int | None) -> str | None:
    """Return the canonical key of an exercise category code.

    The seam that keeps the workout step and set packages from importing ``activity_file_import``, whose
    parser builds the steps they store.

    Args:
        category: The exercise category code, or None.

    Returns:
        The key, or None when the code is None or unknown, or no catalogue is installed.
    """
    if _exercise_catalogue is None or category is None:
        return None
    return _exercise_catalogue.category_key(category)


def resolve_exercise_key(category: int | None, exercise: int | None) -> str | None:
    """Return the canonical key of an exercise within its category.

    Args:
        category: The exercise category code, or None.
        exercise: The exercise code, whose meaning depends on the category, or None.

    Returns:
        The key, or None when either code is None or unknown, or no catalogue is installed.
    """
    if _exercise_catalogue is None or category is None or exercise is None:
        return None
    return _exercise_catalogue.exercise_key(category, exercise)


def register_calorie_operations(operations: activities_contributors.CalorieOperations) -> None:
    """Install the calorie estimation and settlement used by activity trimming.

    Args:
        operations: The calorie operations.
    """
    global _calorie_operations
    _calorie_operations = operations


def estimate_calories(
    user_id: uuid.UUID,
    *,
    activity_type: activity_constants.ActivityType,
    active_seconds: float | None,
    average_power: int | None,
    average_hr: int | None,
    local_date: date,
    db: Session,
) -> activities_contributors.CalorieEstimate | None:
    """Return the installed calorie estimate without writing it.

    Raises:
        RuntimeError: If composition has not installed the calorie operations.
    """
    if _calorie_operations is None:
        raise RuntimeError(
            "The activity calorie operations are not installed; call module_registry.configure_activity_contributors()"
        )
    return _calorie_operations.estimate(
        user_id,
        activity_type=activity_type,
        active_seconds=active_seconds,
        average_power=average_power,
        average_hr=average_hr,
        local_date=local_date,
        db=db,
    )


def stage_estimated_calories(activity_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> None:
    """Stage calorie settlement in the caller's transaction.

    Raises:
        RuntimeError: If composition has not installed the calorie operations.
    """
    if _calorie_operations is None:
        raise RuntimeError(
            "The activity calorie operations are not installed; call module_registry.configure_activity_contributors()"
        )
    _calorie_operations.stage(activity_id, user_id, db)


def register_retained_start_offsets(resolver: activities_contributors.RetainedStartOffsets) -> None:
    """Install the activity-streams resolver for the first sample a trim keeps.

    Args:
        resolver: Callable resolving activity IDs to retained offsets.
    """
    global _retained_start_offsets
    _retained_start_offsets = resolver


def retained_start_offsets(activity_ids: list[uuid.UUID], db: Session) -> Mapping[uuid.UUID, int]:
    """Return the first sample offset each trimmed activity keeps, in one batch.

    The root activity cannot import activity_streams because that package reads the activity row. Composition installs
    the resolver; an activity without samples or with no retained sample keeps its stored trim start.

    Args:
        activity_ids: IDs of the activities to resolve.
        db: Database session.

    Returns:
        The first retained offsets by activity ID.
    """
    if _retained_start_offsets is None or not activity_ids:
        return {}
    return _retained_start_offsets(activity_ids, db)


def clear() -> None:
    """Remove every installed contributor."""
    global _profile_installed, _thumbnail_url_resolver, _media_resolver, _social_resolver, _absorbed_stagers
    global _exercise_catalogue, _records_resolver, _completed_goals_resolver, _calorie_operations
    global _retained_start_offsets
    _profile_installed = False
    _activity_ingestion.clear()
    _profile_activity.clear()
    _thumbnail_url_resolver = None
    _media_resolver = None
    _social_resolver = None
    _records_resolver = None
    _completed_goals_resolver = None
    _absorbed_stagers = None
    _exercise_catalogue = None
    _calorie_operations = None
    _retained_start_offsets = None
