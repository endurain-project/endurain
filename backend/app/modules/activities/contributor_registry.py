"""Process-local registry for installed activity package contributors."""

import uuid
from collections.abc import Mapping, Sequence

from sqlalchemy.orm import Session

import modules.activities.activity.schema as activity_schema
import modules.activities.contributors as activities_contributors

_activity_ingestion: dict[str, activities_contributors.ActivityIngestionContributor] = {}
_file_ingestion: dict[str, activities_contributors.FileIngestionContributor] = {}
_profile_activity: dict[str, activities_contributors.ProfileActivityContributor] = {}
_profile_global: dict[str, activities_contributors.ProfileGlobalContributor] = {}
_profile_installed = False
_thumbnail_url_resolver: activities_contributors.ThumbnailUrlResolver | None = None
_media_resolver: activities_contributors.ActivityMediaResolver | None = None
_exercise_catalogue: activities_contributors.ExerciseCatalogue | None = None


def register_activity_ingestion(contributor: activities_contributors.ActivityIngestionContributor) -> None:
    """Register or replace an activity-ingestion contributor by key.

    Args:
        contributor: The contributor to register.
    """
    _activity_ingestion[contributor.key] = contributor


def register_file_ingestion(contributor: activities_contributors.FileIngestionContributor) -> None:
    """Register or replace a file-ingestion contributor by key.

    Args:
        contributor: The contributor to register.
    """
    _file_ingestion[contributor.key] = contributor


def register_profile_activity(contributor: activities_contributors.ProfileActivityContributor) -> None:
    """Register or replace an activity-scoped profile contributor by key.

    Args:
        contributor: The contributor to register.
    """
    _profile_activity[contributor.key] = contributor


def register_profile_global(contributor: activities_contributors.ProfileGlobalContributor) -> None:
    """Register or replace a global profile contributor by key.

    Args:
        contributor: The contributor to register.
    """
    _profile_global[contributor.key] = contributor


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


def file_ingestion_contributors() -> tuple[activities_contributors.FileIngestionContributor, ...]:
    """Return file-ingestion contributors in registration order.

    Returns:
        File-ingestion contributors in registration order.
    """
    return tuple(_file_ingestion.values())


def profile_activity_contributors() -> tuple[activities_contributors.ProfileActivityContributor, ...]:
    """Return activity-scoped profile contributors in registration order.

    Returns:
        Activity-scoped profile contributors in registration order.

    Raises:
        RuntimeError: If composition has not installed them.
    """
    _require_profile_installed()
    return tuple(_profile_activity.values())


def profile_global_contributors() -> tuple[activities_contributors.ProfileGlobalContributor, ...]:
    """Return global profile contributors in registration order.

    Returns:
        Global profile contributors in registration order.

    Raises:
        RuntimeError: If composition has not installed them.
    """
    _require_profile_installed()
    return tuple(_profile_global.values())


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


def get_file_ingestion_contributor(key: str) -> activities_contributors.FileIngestionContributor | None:
    """Return the file-ingestion contributor registered for a key.

    Args:
        key: The contributor key.

    Returns:
        The contributor, or None when none is registered.
    """
    return _file_ingestion.get(key)


def register_thumbnail_url_resolver(resolver: activities_contributors.ThumbnailUrlResolver) -> None:
    """Install the resolver that turns a stored thumbnail key into a servable URL.

    Args:
        resolver: Callable resolving a stored key and activity ID to a URL.
    """
    global _thumbnail_url_resolver
    _thumbnail_url_resolver = resolver


def resolve_thumbnail_url(key: str | None, activity_id: uuid.UUID) -> str | None:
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

    Returns:
        The servable URL, or ``None`` when there is no key or no installed
        thumbnail subsystem to address it.
    """
    if _thumbnail_url_resolver is None:
        return None
    return _thumbnail_url_resolver(key, activity_id)


def register_media_resolver(resolver: activities_contributors.ActivityMediaResolver) -> None:
    """Install the resolver that reads the media of several activities at once.

    Args:
        resolver: Callable resolving activity IDs to their media.
    """
    global _media_resolver
    _media_resolver = resolver


def resolve_media(
    activity_ids: list[uuid.UUID], db: Session
) -> Mapping[uuid.UUID, Sequence[activity_schema.ActivityMediaEmbedded]]:
    """Return the media of several activities in one batch.

    The seam that keeps the root ``activity`` package from importing
    ``activity_media``, which itself asks the root who owns an activity.

    Args:
        activity_ids: IDs of the activities, already scoped to the requester.
        db: Database session.

    Returns:
        The media keyed by activity ID, empty when there are no IDs or no installed
        media subsystem.
    """
    if _media_resolver is None or not activity_ids:
        return {}
    return _media_resolver(activity_ids, db)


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


def clear() -> None:
    """Remove every installed contributor."""
    global _profile_installed, _thumbnail_url_resolver, _media_resolver, _exercise_catalogue
    _profile_installed = False
    _activity_ingestion.clear()
    _file_ingestion.clear()
    _profile_activity.clear()
    _profile_global.clear()
    _thumbnail_url_resolver = None
    _media_resolver = None
    _exercise_catalogue = None
