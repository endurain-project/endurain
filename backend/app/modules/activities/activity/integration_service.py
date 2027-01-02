"""The activities surface consumed by other modules (Strava, Garmin, gears, account deletion).

A curated set of lookups, re-gearing, aggregation, bulk-delete and derived-artifact
maintenance operations; every function returns schemas or DTOs, never an ORM row.
Writes that publish events (bulk deletes, bulk re-gearing, ingestion) delegate to
``activity.service``, which owns their transaction.
"""

import uuid
from collections.abc import Collection, Mapping, Sequence
from datetime import date, datetime
from typing import Any

from jasil.providers import StateProvider
from sqlalchemy import Select
from sqlalchemy.orm import Session

import core.job_status as core_job_status
import core.logger as core_logger
import core.pagination as core_pagination
import core.sync as core_sync
import modules.activities.activity.bulk_edit_job_service as activity_bulk_edit_job_service
import modules.activities.activity.bulk_edit_state_store as bulk_edit_state_store
import modules.activities.activity.child_access_service as activity_child_access_service
import modules.activities.activity.child_collection_service as activity_child_collection_service
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.detail_window_service as activity_detail_window_service
import modules.activities.activity.ingestion_service as activity_ingestion_service
import modules.activities.activity.privacy_service as activity_privacy_service
import modules.activities.activity.schema as activity_schema
import modules.activities.activity.serializers as activity_serializers
import modules.activities.activity.service as activity_service
import modules.activities.activity.source_crud as activity_source_crud
import modules.activities.contributors as activities_contributors
import modules.gears.contracts as gears_contracts
import modules.gears.gear.constants as gears_constants
import modules.gears.gear.schema as gears_schema
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)

ChildCollection = activity_child_collection_service.ChildCollection


def is_provider_activity_stored(user_id: uuid.UUID, kind: str, external_id: str, db: Session) -> bool:
    """Return whether the user already has an activity from the given provider activity.

    Args:
        user_id: The owning user id.
        kind: The provider, ``strava`` or ``garmin``.
        external_id: The provider's activity id as text.
        db: Database session.

    Returns:
        ``True`` when a source of that provider activity is stored, whichever recording of it.
    """
    return activity_source_crud.provider_source_exists(user_id, kind, external_id, db)


def list_provider_activity_types(
    user_id: uuid.UUID, kind: str, external_ids: Collection[str], db: Session
) -> list[activity_constants.ActivityType]:
    """Return the types of a user's activities that came from the given provider activities.

    Args:
        user_id: The owning user id.
        kind: The provider, ``strava`` or ``garmin``.
        external_ids: The provider's activity ids as text.
        db: Database session.

    Returns:
        One type per provider activity stored.
    """
    return activity_source_crud.list_provider_activity_types(user_id, kind, external_ids, db)


def source_session_start(start: datetime) -> datetime:
    """Return the start a source keeps for one recording of a file or provider activity.

    Args:
        start: The recording's aware start.

    Returns:
        The start in whole seconds.
    """
    return activity_source_crud.floor_to_second(start)


def list_garminconnect_gear_activity_refs(
    user_id: uuid.UUID,
    db: Session,
    *,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
) -> list[activity_contracts.ActivityGarminGearRef]:
    """Return one bounded page of a user's activities that carry Garmin Connect gear ids.

    Args:
        user_id: The owning user id.
        db: Database session.
        after_id: Return only activities with an id greater than this; pass the last id of the
            previous page to continue.
        limit: Maximum number of rows to return.

    Returns:
        The activity id and Garmin gear ids of each match, in id order; empty when the page is past the end.
    """
    return activity_crud.get_garminconnect_gear_activity_refs(user_id, db, after_id=after_id, limit=limit)


def assign_activities_gear(
    user_id: uuid.UUID,
    gear_assignments: Mapping[uuid.UUID, Sequence[uuid.UUID]],
    db: Session,
) -> int:
    """Give many of a user's activities gear, each in place of the gear of its type they carry.

    Stages the change and its events; the caller commits.

    Args:
        user_id: The owning user id (ownership is enforced by the update).
        gear_assignments: The gear each activity takes, in order of preference, by activity id; every gear is the
            user's. The first gear of each type the activity type takes is kept.
        db: Database session.

    Returns:
        The number of activities updated.
    """
    return activity_service.assign_gear(user_id, gear_assignments, db, source="api:assign_activities_gear")


def fitting_gear_ids(
    activity_type: activity_constants.ActivityType | None,
    gear_ids: Sequence[uuid.UUID],
    gear_types: Mapping[uuid.UUID, gears_schema.GearType],
) -> list[uuid.UUID]:
    """Keep the gear an activity of a type takes, the first of each gear type, from gear whose types are known.

    Args:
        activity_type: The activity's type, or ``None`` when it has none.
        gear_ids: The gear, in order of preference.
        gear_types: The type of each gear; a gear left out is dropped.

    Returns:
        The gear ids kept, in the order given.
    """
    return activity_service.fitting_gear_ids(activity_type, gear_ids, gear_types)


def resolve_fitting_gear_ids(
    user_id: uuid.UUID,
    activity_type: activity_constants.ActivityType | None,
    gear_ids: Sequence[uuid.UUID],
    db: Session,
) -> list[uuid.UUID]:
    """Return the gear an activity of a type can carry, out of a user's gear offered in order of preference.

    A gear is kept when it is the user's, its type is one the activity type takes, and no gear before it is of its
    type: a provider's gear listed before the default gear wins over the default of its type.

    Args:
        user_id: The user whose gear is offered; another user's gear is dropped.
        activity_type: The type of the activity.
        gear_ids: The gear offered, the preferred first.
        db: Database session.

    Returns:
        The gear kept, in the order offered.
    """
    return activity_service.resolve_fitting_gear_ids(user_id, activity_type, gear_ids, db)


def require_gear_fits(
    user_id: uuid.UUID,
    activity_type: activity_constants.ActivityType,
    gear_ids: Collection[uuid.UUID],
    db: Session,
) -> None:
    """Require gear to be the user's and to fit an activity type: a gear type it may use, one gear of each.

    Args:
        user_id: The user who must own the gear.
        activity_type: The type of the activity the gear is for.
        gear_ids: The gear.
        db: Database session.

    Raises:
        NotFoundError: If a gear does not exist or is not the user's.
        InvalidInputError: If a gear's type does not fit the activity type, or two gears are of one type.
    """
    activity_service.require_gear_fits(user_id, activity_type, gear_ids, db)


def count_activities_refusing_gear_type(
    gear_id: uuid.UUID,
    user_id: uuid.UUID,
    gear_type: gears_schema.GearType,
    same_type_gear_ids: Collection[uuid.UUID],
    db: Session,
) -> int:
    """Count a user's activities holding a gear that would not take it as another gear type.

    Args:
        gear_id: The gear.
        user_id: Owner user ID.
        gear_type: The gear type the gear would become.
        same_type_gear_ids: The user's other gears of that type.
        db: Database session.

    Returns:
        How many of the activities holding the gear would not take it.
    """
    return activity_crud.count_activities_refusing_gear_type(gear_id, user_id, gear_type, same_type_gear_ids, db)


def clear_activities_gear(gear_id: uuid.UUID, user_id: uuid.UUID, limit: int, db: Session) -> int:
    """Unassign a gear from up to ``limit`` of a user's activities that carry it; the caller commits.

    Args:
        gear_id: The gear being removed.
        user_id: The owning user id.
        limit: The most activities to update.
        db: Database session.

    Returns:
        The number of activities updated.
    """
    return activity_service.clear_activities_gear(gear_id, user_id, limit, db, source=gears_constants.DELETION_SOURCE)


def is_gear_on_activities(gear_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> bool:
    """Tell whether any of a user's activities carries a gear.

    Args:
        gear_id: The gear.
        user_id: The owning user id.
        db: Database session.

    Returns:
        Whether one does.
    """
    return bool(activity_crud.list_gear_used_outside([gear_id], [], user_id, db))


def get_gear_usage_totals(
    gear_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session
) -> dict[uuid.UUID, gears_contracts.UsageTotals]:
    """Return the total distance and moving time a user recorded against each of a set of gears.

    Args:
        gear_ids: The gears to accumulate usage for.
        user_id: The gears' owner; only their activities count.
        db: Database session.

    Returns:
        Totals per gear id; every requested id is present, with zeroes when the gear has no activities.
    """
    return activity_crud.sum_gear_usage(gear_ids, user_id, db)


def get_gear_usage_totals_by_window(
    gear_id: uuid.UUID,
    user_id: uuid.UUID,
    windows: Sequence[gears_contracts.UsageWindow],
    db: Session,
) -> dict[uuid.UUID, gears_contracts.UsageTotals]:
    """Return per-window usage totals for one gear, in a single query.

    Used to attribute a gear's activities to whichever component was fitted at
    the time. Window bounds are calendar dates evaluated in each activity's own
    timezone, which is why this lives in the activities module rather than being
    joined from the gears side.

    Args:
        gear_id: The gear whose activities to accumulate.
        user_id: The gear's owner; only their activities count.
        windows: The date windows to accumulate over, keyed by the caller.
        db: Database session.

    Returns:
        Totals per window key; every requested key is present, zeroed when the
        window matched nothing.
    """
    return activity_crud.sum_gear_usage_by_window(gear_id, user_id, windows, db)


def list_user_activities_page(
    user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int,
    num_records: int,
) -> list[activity_schema.ActivityRead]:
    """Return one page of a user's own activities, newest first, the legs of multisport activities included.

    It is always the owner reading their own data, so no visibility mask applies. Pages are counted from the newest
    activity, so an activity added or deleted between two pages shifts the later ones; a caller that must miss none
    reads :func:`list_user_activity_ids` and then :func:`get_user_activities_by_ids`.

    Args:
        user_id: The owning user id.
        page_number: 1-based page number.
        num_records: Page size.
        db: Database session.

    Returns:
        The page of activities, empty when the page is past the end.
    """
    return activity_crud.get_user_activities_with_pagination(
        user_id=user_id,
        db=db,
        page_number=page_number,
        num_records=num_records,
        sort_by="start_time",
        sort_order="desc",
        user_is_owner=True,
        include_legs=True,
    )


def list_own_activities_in_range(
    user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int,
    num_records: int,
    start_date: date | None,
    end_date: date | None,
) -> tuple[list[activity_schema.ActivityRead], int]:
    """Return one page of the activities a user's own list shows between two local dates, and how many there are.

    A multisport activity is listed once, without its legs, on the day it started.

    Args:
        user_id: The owning user id.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.
        start_date: First local date, or None for no first date.
        end_date: Last local date, or None for no last date.

    Returns:
        The page of activities, newest first, and the number of activities on all pages.
    """
    activities = activity_crud.get_user_activities_with_pagination(
        user_id=user_id,
        db=db,
        page_number=page_number,
        num_records=num_records,
        start_date=start_date,
        end_date=end_date,
        user_is_owner=True,
    )
    total = activity_service.count_user_activities(user_id, db, start_date=start_date, end_date=end_date)
    return activities, total


def list_user_activity_ids(user_id: uuid.UUID, db: Session) -> list[uuid.UUID]:
    """Return the ids of all of a user's activities, newest first, the legs of multisport activities included.

    Args:
        user_id: The owning user id.
        db: Database session.

    Returns:
        The activity ids.
    """
    return activity_crud.list_user_activity_ids(user_id, db)


def get_user_activities_by_ids(
    user_id: uuid.UUID, activity_ids: Sequence[uuid.UUID], db: Session
) -> list[activity_schema.ActivityRead]:
    """Return some of a user's own activities as their owner reads them.

    Args:
        user_id: The owning user id.
        activity_ids: The activities to read.
        db: Database session.

    Returns:
        The activities in the order of ``activity_ids``; one that does not exist or is not the user's is absent.
    """
    return activity_crud.get_user_activities_by_ids(user_id, activity_ids, db)


def list_track_refs_after(
    user_id: uuid.UUID,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
    db: Session,
) -> list[activity_contracts.ActivityTrackRef]:
    """Return one keyset slice of the user's own activities that may carry a track on the global map, newest first.

    The owner reads their own activities, so no visibility mask applies, and hidden activities are listed; virtual
    activities are left out.

    Args:
        user_id: The owning user id.
        after: The ``(start_time, id)`` of the last reference already read, or ``None`` for the first slice.
        limit: Maximum number of references to return.
        db: Database session.

    Returns:
        The references, newest first, with their type, name, distance, moving time, instants and local start and end
        dates.
    """
    return activity_crud.get_track_refs_after(user_id, after, limit, db)


def total_user_activities_in_timeframe_by_types(
    user_id: uuid.UUID,
    activity_types: list[int],
    start: datetime,
    end: datetime,
    db: Session,
    *,
    exclude_hidden: bool = True,
) -> activity_contracts.ActivityTotals:
    """Add up a user's own activities of the given types within a window.

    Used by goal progress. Activities their owner hid are excluded by default.
    The database does the summing, so the cost does not grow with the activities.

    Args:
        user_id: The owning user id.
        activity_types: Sport type codes to include.
        start: Inclusive start of the window.
        end: Inclusive end of the window.
        db: Database session.
        exclude_hidden: Whether to skip activities marked hidden.

    Returns:
        The count and the sums; all zero when there are none.
    """
    return activity_crud.sum_user_activities_per_timeframe_and_activity_types(
        user_id,
        activity_types,
        start,
        end,
        db,
        exclude_hidden=exclude_hidden,
    )


def list_counted_activities(
    activity_ids: Collection[uuid.UUID], db: Session
) -> list[activity_contracts.CountedActivity]:
    """Return what totals count of some activities: the stand-alone ones, and the legs in place of a multisport one.

    Args:
        activity_ids: The activities; one hidden from everyone counts for nobody.
        db: Database session.

    Returns:
        The activities that count, in no particular order.
    """
    return activity_crud.list_counted_activities(activity_ids, db)


def list_activities_reaching_totals(
    targets: Sequence[activity_contracts.TotalTarget],
    activity_ids: Collection[uuid.UUID],
    requester_user_id: uuid.UUID,
    db: Session,
) -> list[tuple[activity_contracts.TotalTarget, uuid.UUID]]:
    """Return which of some activities brought a running total to its target, as one viewer may see them.

    Activities are added up in the order they started, so at most one reaches each target. Another viewer's totals
    hold only the activities they may see, without those that hide their start or the measure: what the owner sees and
    what another viewer sees can therefore differ, and nothing tells that there is more to see.

    Args:
        targets: The totals to reach.
        activity_ids: The activities to look for.
        requester_user_id: The authenticated viewer.
        db: Database session.

    Returns:
        Each target one of the activities reached, with that activity.
    """
    own = [target for target in targets if target.user_id == requester_user_id]
    others = [target for target in targets if target.user_id != requester_user_id]
    reached: list[tuple[activity_contracts.TotalTarget, uuid.UUID]] = []
    if own:
        found = activity_crud.list_activities_reaching_totals(
            own, activity_ids, db, user_is_owner=True, followee_ids=[]
        )
        reached += [(own[index], activity_id) for index, activity_id in found]
    if others:
        followee_ids = activity_child_access_service.list_visible_followee_ids(requester_user_id, db)
        found = activity_crud.list_activities_reaching_totals(
            others, activity_ids, db, user_is_owner=False, followee_ids=followee_ids
        )
        reached += [(others[index], activity_id) for index, activity_id in found]
    return reached


def get_user_profile_summary(
    user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    anchor: date | None = None,
) -> activity_contracts.UserProfileActivitySummary:
    """Return the activity summaries shown on a user's profile.

    Args:
        user_id: The profile owner's user ID.
        requester_user_id: The authenticated caller.
        db: Database session.
        anchor: The caller's local calendar date, or None to resolve it server-side.

    Returns:
        The current-week and current-month visible stats and activity count.
    """
    return activity_service.user_profile_summary(user_id, requester_user_id, db, anchor=anchor)


def count_weekly_activity(
    user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    first_weekday_index: int,
    activity_types: Sequence[activity_constants.ActivityType],
    started_by: datetime,
) -> list[activity_contracts.ActiveWeek]:
    """Count the activities of each week of a user and the days they were active.

    Another user counts only the activities they may see, without the ones that hide their start time.

    Args:
        user_id: The activities' owner.
        requester_user_id: The authenticated caller.
        db: Database session.
        first_weekday_index: The day weeks start on, Monday being zero and Sunday six.
        activity_types: The activity types that count; every type when empty.
        started_by: The latest start that counts.

    Returns:
        One entry per week with at least one activity that counts, oldest first.
    """
    return activity_service.count_weekly_activity(
        user_id,
        requester_user_id,
        db,
        first_weekday_index=first_weekday_index,
        activity_types=activity_types,
        started_by=started_by,
    )


def list_active_days(
    user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    start_date: date,
    end_date: date,
    activity_types: Sequence[activity_constants.ActivityType],
    started_by: datetime,
) -> list[activity_contracts.ActiveDay]:
    """Return the days of a range a user was active on, counted as :func:`count_weekly_activity` counts them.

    Args:
        user_id: The activities' owner.
        requester_user_id: The authenticated caller.
        db: Database session.
        start_date: The first day.
        end_date: The last day.
        activity_types: The activity types that count; every type when empty.
        started_by: The latest start that counts.

    Returns:
        One entry per day with at least one activity that counts, oldest first.
    """
    return activity_service.list_active_days(
        user_id,
        requester_user_id,
        db,
        start_date=start_date,
        end_date=end_date,
        activity_types=activity_types,
        started_by=started_by,
    )


def ingest_parsed_activity(
    parsed: activity_contracts.ParsedActivity, db: Session, *, allow_recompute: bool = False
) -> activity_contracts.IngestResult:
    """Stage a parsed activity, or merge it into the effort of the owner's it records; the caller commits.

    Takes the owner's matching lock first, so the caller should commit promptly.

    Args:
        parsed: The canonical parsed activity.
        db: Database session.
        allow_recompute: Whether the caller can recompute an activity from a better source.

    Returns:
        The outcome and the activity it concerns.
    """
    return activity_ingestion_service.ingest(parsed, db, allow_recompute=allow_recompute)


def ingest_parsed_group(
    parent: activity_contracts.ParsedActivity,
    legs: list[activity_contracts.ParsedActivity],
    db: Session,
    *,
    allow_recompute: bool = False,
) -> activity_contracts.IngestResult:
    """Stage a multisport activity and its legs, or merge it into the effort it records; the caller commits.

    Args:
        parent: The multisport activity.
        legs: Its legs, in time order.
        db: Database session.
        allow_recompute: Whether the caller can recompute an activity from a better source.

    Returns:
        The outcome and the activities the athlete sees.
    """
    return activity_ingestion_service.ingest_group(parent, legs, db, allow_recompute=allow_recompute)


def attach_source(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    source: activity_contracts.NewSource,
    db: Session,
    *,
    is_primary: bool = False,
) -> activity_schema.ActivityRead:
    """Stage a source on an activity a recording of the same effort came from; the caller commits.

    Args:
        activity_id: The activity.
        user_id: The owner.
        source: The source to add.
        db: Database session.
        is_primary: Whether the activity's data comes from it from now on.

    Returns:
        The activity as it reads now.
    """
    return activity_privacy_service.attach_source(activity_id, user_id, source, db, is_primary=is_primary)


def attach_if_same_effort(
    user_id: uuid.UUID, source: activity_contracts.NewSource, sport: int, start: datetime, end: datetime, db: Session
) -> bool:
    """Attach a source to the owner's activity of the same effort, if they have one; the caller commits.

    Args:
        user_id: The owner.
        source: The recording's source.
        sport: The recording's stored sport type.
        start: When the recording starts, aware.
        end: When the recording ends, aware.
        db: Database session.

    Returns:
        ``True`` when the owner held the source or it was attached; ``False`` when the effort is new to them.
    """
    return activity_ingestion_service.attach_if_same_effort(user_id, source, sport, start, end, db)


def count_owners_after(after: uuid.UUID | None, db: Session) -> int:
    """Count the users who own activities after a position, in id order.

    Args:
        after: Count the users after this id; ``None`` counts them all.
        db: Database session.

    Returns:
        How many there are.
    """
    return activity_crud.count_owners_after(after, db)


def list_owner_ids_after(after: uuid.UUID | None, limit: int, db: Session) -> list[uuid.UUID]:
    """List the users who own activities, in id order, after a position.

    Args:
        after: List the users after this id; ``None`` from the first.
        limit: The most ids to return.
        db: Database session.

    Returns:
        Up to ``limit`` user ids.
    """
    return activity_crud.list_owner_ids_after(after, limit, db)


def restore_match(
    user_id: uuid.UUID,
    activity: activity_contracts.ActivityCore,
    sources: Collection[activity_contracts.NewSource],
    db: Session,
    *,
    exclude: Collection[uuid.UUID] = (),
) -> uuid.UUID | None:
    """Return the owner's activity an archive restores again, by a source or by the same effort.

    Args:
        user_id: The owner.
        activity: The archived activity.
        sources: Its archived sources.
        db: Database session.
        exclude: Activities the restore has stored itself, which do not count.

    Returns:
        The activity's id, or ``None`` when the owner has none.
    """
    return activity_ingestion_service.restore_match(user_id, activity, sources, db, exclude=exclude)


def regroup_restored_legs(parent_id: uuid.UUID, leg_ids: Collection[uuid.UUID], db: Session) -> None:
    """Stage activities the owner stored on their own as legs of a restored multisport activity; the caller commits.

    Args:
        parent_id: The restored multisport activity.
        leg_ids: The activities that become its legs.
        db: Database session.
    """
    activity_service.regroup_restored_legs(parent_id, leg_ids, db)


def lock_for_recompute(
    activity_id: uuid.UUID, expected_file_id: uuid.UUID | None, incoming_precedence: int, db: Session
) -> bool:
    """Lock an activity and check it may still be recomputed from a better source; the lock lasts to the commit.

    Args:
        activity_id: The activity.
        expected_file_id: The file row it referenced when matched.
        incoming_precedence: The precedence of the better source.
        db: Database session.

    Returns:
        ``True`` when it still references that file and holds no source as good as the incoming one.
    """
    return activity_service.lock_for_recompute(activity_id, expected_file_id, incoming_precedence, db)


def apply_recomputed_analysis(
    activity_id: uuid.UUID,
    parsed: activity_contracts.ActivityCore,
    analysis_version: int,
    *,
    take_text: bool,
    db: Session,
) -> bool:
    """Stage the values a better source of the activity computed, and its start; the caller commits.

    Publishes ``activity.updated`` on commit, naming every column written: the derived ones, ``analysis_version`` and
    ``start_time``, and the name, description and ``version`` when the activity takes the source's text.

    Args:
        activity_id: The activity.
        parsed: The activity as the better source parsed it; its ``user_id`` must be the owner's.
        analysis_version: The version of the analysis that computed the values.
        take_text: Whether the activity also takes the source's name and description, bumping ``version``.
        db: Database session.

    Returns:
        ``True`` when the owner's activity exists and was updated.
    """
    return activity_service.apply_recomputed_analysis(activity_id, parsed, analysis_version, take_text=take_text, db=db)


def replace_file_id(
    activity_id: uuid.UUID, expected_file_id: uuid.UUID | None, file_id: uuid.UUID | None, db: Session
) -> bool:
    """Stage the retained file row an activity references, while it references the expected one; the caller commits.

    Args:
        activity_id: The activity.
        expected_file_id: The row it must reference now.
        file_id: The row it references from now on; ``None`` when it keeps no file.
        db: Database session.

    Returns:
        ``True`` when it did and was updated.
    """
    return activity_crud.replace_file_id(activity_id, expected_file_id, file_id, db)


def release_file_references(file_ids: Sequence[uuid.UUID], analysis_version: int, db: Session) -> set[uuid.UUID]:
    """Stage the clearing of the file reference of the activities that reference the given file rows, to expire them.

    A file stays referenced when any activity referencing it is below ``analysis_version``. ``version`` and
    ``updated_at`` do not change. The activities are locked before the caller locks the file rows. The caller commits.

    Args:
        file_ids: The retained file rows.
        analysis_version: The current analysis version.
        db: Database session.

    Returns:
        The file rows no activity references any more.
    """
    return activity_crud.release_file_references(file_ids, analysis_version, db)


def lock_user_matching(user_id: uuid.UUID, db: Session) -> None:
    """Take the owner's matching lock until the transaction ends.

    A change to an activity's file or sources then waits for an import that is matching, and the other way round.

    Args:
        user_id: The owner.
        db: Database session, in the transaction that changes the activity.
    """
    activity_source_crud.lock_user_matching(user_id, db)


def set_file_source_precedence(activity_id: uuid.UUID, file_sha256: str, precedence: int, db: Session) -> None:
    """Stage the precedence of an activity's file source of the given content; the caller commits.

    Args:
        activity_id: The activity.
        file_sha256: Hex SHA-256 of the file the source identifies.
        precedence: The precedence to store.
        db: Database session.
    """
    activity_source_crud.set_file_source_precedence(activity_id, file_sha256, precedence, db)


def get_activity_id_by_source(
    user_id: uuid.UUID, source: activity_contracts.NewSource, db: Session
) -> uuid.UUID | None:
    """Return the activity a user's source identity already belongs to.

    Args:
        user_id: The owner.
        source: The identity: a provider id or a file hash, with its recording start.
        db: Database session.

    Returns:
        The activity's id, or ``None`` when the user has no such source.
    """
    return activity_source_crud.get_activity_id_by_source(user_id, source, db)


def set_provider_primary(activity_id: uuid.UUID, kind: str, external_id: str, db: Session) -> bool:
    """Stage that an activity's data comes from its source of a provider activity; the caller commits.

    An activity without that source keeps the primary it has.

    Args:
        activity_id: The activity.
        kind: ``garmin`` or ``strava``.
        external_id: The provider's activity id as text.
        db: Database session.

    Returns:
        ``True`` when the activity has that source.
    """
    return activity_source_crud.set_provider_primary(activity_id, kind, external_id, db)


def set_start_point(activity_id: uuid.UUID, latitude: float, longitude: float, db: Session) -> bool:
    """Stage the start point of an activity that has none; the caller commits.

    Args:
        activity_id: The activity.
        latitude: Latitude in degrees.
        longitude: Longitude in degrees.
        db: Database session.

    Returns:
        ``True`` when the activity had no start point and took this one.
    """
    return activity_crud.set_start_point(activity_id, latitude, longitude, db)


def lock_against_regrouping(activity_id: uuid.UUID, db: Session) -> None:
    """Keep an activity from becoming a multisport leg until the transaction ends.

    A regroup locks the activities it makes legs ``FOR UPDATE``, so it waits for this transaction, or this lock waits
    for the regroup to commit and a read after it sees the activity as a leg. Edits of the activity do not wait.

    Args:
        activity_id: The activity.
        db: Database session, in the transaction that writes on the activity.
    """
    activity_crud.lock_key_share(activity_id, db)


def stage_linked_sources(
    parsed: activity_contracts.ParsedActivity, result: activity_contracts.IngestResult, db: Session
) -> None:
    """Stage the identities the importer knows a recording also has, on the activity it ended in.

    For a caller that recomputed the activity after a ``BETTER_SOURCE`` outcome, which stages none itself.

    Args:
        parsed: The recording; for a group, its parent.
        result: The final outcome of storing the recording, after the recompute.
        db: Database session; the caller commits.
    """
    activity_ingestion_service.stage_linked_sources(parsed, result, db)


def mark_strava_sources_bulk_imported(
    activity_id: uuid.UUID, user_id: uuid.UUID, external_ids: Collection[str], db: Session
) -> None:
    """Make the owner's Strava sources of an activity, or of its legs, the bulk import's once its file is on it.

    Unlinking Strava then keeps the Strava ids. Only a source whose activity holds a source of another kind changes,
    so the activity's visibility, recompute and deletion by an unlink are as they were. Each activity, the top-level one
    or a leg, whose source changed is touched.

    Args:
        activity_id: The top-level activity the file is on.
        user_id: The owner.
        external_ids: The Strava activity ids the export lists the file under, as text.
        db: Database session; the caller commits.
    """
    changed = activity_source_crud.mark_strava_sources_bulk_imported(activity_id, user_id, external_ids, db)
    for changed_id in changed:
        activity_crud.touch_activity(changed_id, db)
    if changed:
        logger.debug(
            "Strava sources held by a sync marked as the export's, so unlinking Strava keeps the Strava ids",
            extra=core_logger.context(activity_id=activity_id, user_id=user_id),
        )


def is_live_strava_activity(activity_id: uuid.UUID, db: Session) -> bool:
    """Return whether an activity's only sources are Strava's.

    Args:
        activity_id: The activity.
        db: Database session.

    Returns:
        ``True`` when it has a Strava source and no other.
    """
    return activity_crud.is_live_strava_activity(activity_id, db)


def _list_sources_for_profile(
    activity_ids: list[uuid.UUID], db: Session
) -> Sequence[activity_contracts.SourceArchiveRecord]:
    """Return the archive records of the sources of the given activities.

    Args:
        activity_ids: IDs of the activities to export.
        db: Database session.

    Returns:
        One record per source.
    """
    return activity_service.export_sources(activity_ids, db)


def _restore_sources_from_profile(
    records: list[dict[str, Any]],
    original_activity_id: uuid.UUID,
    new_activity: activity_schema.ActivityRead,
    db: Session,
) -> int:
    """Stage the archived sources of one restored activity.

    Args:
        records: The archived source records of the whole profile.
        original_activity_id: The archive-local key of the activity the records were exported under.
        new_activity: The restored activity.
        db: Database session; the caller commits.

    Returns:
        How many sources were stored; one the user already holds is left out.
    """
    own = [
        activity_contracts.SourceArchiveRecord.model_validate(record)
        for record in records
        if users_profile_contracts.archived_id(record.get("activity_id")) == original_activity_id
    ]
    return activity_service.stage_restored_sources(own, new_activity, db)


def sources_profile_contributor() -> activities_contributors.ProfileActivityContributor:
    """Return the activity-sources profile contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.ProfileActivityContributor(
        key="sources",
        archive_path="data/activity_sources.json",
        count_key="activity_sources",
        split=False,
        export=_list_sources_for_profile,
        restore=_restore_sources_from_profile,
    )


def restore_activity(
    activity: activity_contracts.ActivityCore,
    db: Session,
    *,
    parent: activity_schema.ActivityRead | None = None,
) -> activity_schema.ActivityRead:
    """Persist an activity from a profile restore **without** publishing events.

    Deliberately not the ``store_parsed_activity`` ingestion seam: a bulk restore
    must not publish ``activity.created`` per row. Doing so would spam the user
    with one "new activity" notification each and, on the in-process bus, render
    every map thumbnail and reverse-geocode inline inside the import loop. The
    derived artifacts are re-created afterwards by the scheduled thumbnail and
    geocoding backfills — the reconciliation nets that
    exist for exactly this case.

    The row is staged and flushed, not committed: the importer restores the
    activity's components against the returned id and commits the whole activity
    as one unit.

    The row is not stamped with an analysis version, so it stays at 0 and the reprocess data migration recomputes it
    from its restored file. It is stored with an unknown source, which its archived sources replace when they are
    restored (``activity.service.stage_restored_sources``), so it is never without one.

    Args:
        activity: The activity to persist.
        db: Database session.
        parent: The restored multisport activity this one is a leg of, or ``None`` for any other. The leg takes the
            parent's privacy fields, as an ingested leg does.

    Returns:
        The staged activity, with its generated id.
    """
    if parent is not None:
        activity = activity.model_copy(
            update={field: getattr(parent, field) for field in activity_constants.PRIVACY_FIELDS}
        )
    return activity_crud.create_activity(activity, db, parent_activity_id=parent.id if parent is not None else None)


def store_parsed_activity(
    parsed: activity_contracts.ParsedActivity,
    db: Session,
) -> activity_schema.ActivityRead:
    """Stage a canonical parsed activity through the ingestion seam.

    The activity, its components and the ``activity.created`` event are staged
    together; the caller commits.

    Args:
        parsed: Parsed root and child data to store.
        db: Database session.

    Returns:
        The stored activity.
    """
    return activity_ingestion_service.store_parsed_activity(parsed, db)


def store_manual_activity(
    parsed: activity_contracts.ParsedActivity,
    db: Session,
    *,
    app: activity_contracts.SourceApp = activity_contracts.SourceApp(),
) -> activity_schema.ActivityRead:
    """Stage an activity the athlete entered by hand through the ingestion seam.

    The activity and the ``activity.created`` event are staged together; the caller commits. An entry of the same
    effort as an activity the owner already has is refused, not attached.

    Args:
        parsed: The canonical parsed activity, with no recording source and no components.
        db: Database session.
        app: The app it was entered with.

    Returns:
        The stored activity.

    Raises:
        SameEffortExistsError: When the owner has an activity of the same effort; it names that activity.
        ProcessingError: When the activity could not be created.
    """
    return activity_ingestion_service.ingest_manual(parsed, db, app=app)


def ingest_unrecorded_activity(
    parsed: activity_contracts.ParsedActivity, db: Session
) -> activity_contracts.IngestResult:
    """Stage an activity an import lists without a recording, or find the one the owner has; the caller commits.

    Takes the owner's matching lock first, so the caller should commit promptly. An activity the owner holds already
    (one of its linked identities, or its effort) is returned, not refused, so the caller can finish what the import
    brings with it.

    Args:
        parsed: The canonical parsed activity, with no recording and no components.
        db: Database session.

    Returns:
        The outcome and the activity it concerns: ``CREATED``, or ``EXISTING`` or ``ATTACHED`` for an activity the owner
        has.

    Raises:
        ProcessingError: When the activity could not be created.
    """
    return activity_ingestion_service.ingest_unrecorded(parsed, db)


def list_standalone_activities_starting_between(
    user_id: uuid.UUID, earliest: datetime, latest: datetime, db: Session
) -> list[activity_schema.ActivityRead]:
    """Return a user's activities that are neither a leg nor a multisport activity and start within a window.

    Args:
        user_id: The owner.
        earliest: The earliest start, inclusive.
        latest: The latest start, inclusive.
        db: Database session.

    Returns:
        The activities, earliest start first.
    """
    return activity_crud.get_standalone_activities_starting_between(user_id, earliest, latest, db)


def regroup_legs(
    parent: activity_contracts.ParsedActivity,
    leg_ids: Sequence[uuid.UUID],
    db: Session,
    *,
    activity_id: uuid.UUID | None = None,
    file_id: uuid.UUID | None = None,
) -> activity_schema.ActivityRead | None:
    """Stage a multisport activity over activities that were stored on their own, which become its legs.

    The parent, the legs' new parent and privacy, and the audit rows of the legs whose visibility changed are staged
    together and no event is published; the caller commits.

    Args:
        parent: The parsed multisport activity, with the hash of its file as its source.
        leg_ids: The activities that become its legs.
        db: Database session.
        activity_id: The ID the parent is stored under, or ``None`` to generate one.
        file_id: The retained source file row the parent references, or ``None``.

    Returns:
        The staged parent, or ``None`` when nothing was staged: a leg is gone or is no longer standalone, or the
        parent's source is already stored.
    """
    return activity_service.regroup_legs(parent, leg_ids, db, activity_id=activity_id, file_id=file_id)


def select_heatmap_activity_ids(
    user_id: uuid.UUID,
    db: Session,
    *,
    scope: activity_constants.HeatmapScope,
    activity_types: Sequence[activity_constants.ActivityType] | None,
    start_date: date | None,
    end_date: date | None,
) -> Select[uuid.UUID]:
    """Return a query for the ids of the activities that count towards a user's heatmap.

    Another user's activity counts only in the ``visible`` scope and only when the user may see its map. Legs are
    included and multisport activities hold no samples; hidden and virtual activities are left out. A type filter keeps
    an activity of one of the types and the legs of a multisport activity of one of them, and the date range is
    evaluated in each activity's own timezone.

    Args:
        user_id: The user the heatmap is for.
        db: Database session.
        scope: Whose activities count.
        activity_types: Optional activity types filter.
        start_date: Optional inclusive start date filter.
        end_date: Optional inclusive end date filter.

    Returns:
        A select of activity ids, for a caller to use in an ``IN``.
    """
    return activity_service.select_heatmap_activity_ids(
        user_id, db, scope=scope, activity_types=activity_types, start_date=start_date, end_date=end_date
    )


def get_leg_ids_by_parent(
    parent_ids: Sequence[uuid.UUID], db: Session, *, without_live_strava: bool = False
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Return the legs of several multisport activities, each parent's in start order.

    Args:
        parent_ids: IDs of the activities to look the legs of up.
        db: Database session.
        without_live_strava: Whether to leave out the legs that are live Strava API data, which only their owner may
            see, for what is built from the legs to be shown to others.

    Returns:
        The leg IDs by parent, earliest start first; an activity with no legs (left) is absent.
    """
    return activity_crud.get_leg_ids_by_parent(parent_ids, db, without_live_strava=without_live_strava)


def get_types_of_activities(
    activity_ids: Sequence[uuid.UUID], db: Session
) -> dict[uuid.UUID, activity_constants.ActivityType]:
    """Return the sport of several activities, with one query that reads only the id and type.

    Args:
        activity_ids: IDs of the activities.
        db: Database session.

    Returns:
        The type by activity ID; an activity that does not exist is absent.
    """
    return activity_crud.get_types_of_activities(activity_ids, db)


def get_activity_with_social(
    activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session
) -> activity_schema.ActivityRead:
    """Return an activity the requester owns or may see, with its likes and comment summary, as the read route does.

    Args:
        activity_id: The activity to read.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The activity, visibility-masked for a non-owner, with ``social`` set unless it is a leg.

    Raises:
        NotFoundError: When the activity does not exist or is not visible to the requester.
    """
    return activity_service.get_activity_with_social(activity_id, requester_user_id, db)


def get_activity(activity_id: uuid.UUID, db: Session) -> activity_schema.ActivityRead | None:
    """Return an activity without a permission check, for a system-level caller that has no requester.

    Args:
        activity_id: ID of the activity.
        db: Database session.

    Returns:
        The activity, or ``None`` when it does not exist.
    """
    return activity_crud.get_activity_by_id(activity_id, db)


def apply_reprocessed_analysis(
    activity_id: uuid.UUID,
    parsed: activity_contracts.ActivityCore,
    analysis_version: int,
    expected_file_id: uuid.UUID | None,
    db: Session,
) -> bool:
    """Stage the values a fresh analysis of the activity's file computed, and stamp the analysis version.

    Only the derived columns are written: whatever the owner, a provider or geocoding owns stays as it is, and
    ``version`` does not change. Publishes ``activity.updated`` on commit, naming the derived columns and
    ``analysis_version``, so a subscriber that depends on the analysis settles again. The caller commits.

    Args:
        activity_id: ID of the activity.
        parsed: The activity as the analysis parsed it; its ``user_id`` must be the activity's owner.
        analysis_version: The version of the analysis that computed the values.
        expected_file_id: The file row the analysis read; the write is refused when the activity references another
            since, or is no longer below ``analysis_version``, which a better source recomputed it from.
        db: Database session.

    Returns:
        True when the owner's activity exists, still references that file, is below ``analysis_version`` and was
        updated, False otherwise.
    """
    return activity_service.apply_reprocessed_analysis(activity_id, parsed, analysis_version, expected_file_id, db)


def count_without_heart_rate_source_after(after: uuid.UUID | None, db: Session) -> int:
    """Count the activities that reference a retained file and have no heart-rate source, after a position.

    Args:
        after: Count the activities after this id; ``None`` from the first.
        db: Database session.

    Returns:
        How many there are.
    """
    return activity_crud.count_without_heart_rate_source_after(after, db)


def list_ids_without_heart_rate_source_after(after: uuid.UUID | None, limit: int, db: Session) -> list[uuid.UUID]:
    """List the activities that reference a retained file and have no heart-rate source, in id order after a position.

    Args:
        after: List the activities after this id; ``None`` from the first.
        limit: Maximum number of ids to return.
        db: Database session.

    Returns:
        Up to ``limit`` ids.
    """
    return activity_crud.list_ids_without_heart_rate_source_after(after, limit, db)


def fill_heart_rate_source(
    activity_id: uuid.UUID, file_id: uuid.UUID, source: activity_constants.HeartRateSource, db: Session
) -> int:
    """Stage the heart-rate source a retained file names on the activity that references it and its legs without a file.

    Only those with an average heart rate and no source take it. ``version`` does not change, ``updated_at`` moves and
    no event is published. The caller commits.

    Args:
        activity_id: The activity whose file was read.
        file_id: The file row that was read; nothing is written when the activity references another since.
        source: The source the file names.
        db: Database session.

    Returns:
        How many activities took the source.
    """
    return activity_crud.fill_heart_rate_source(activity_id, file_id, source, db)


def count_lap_swims_without_lengths_after(after: uuid.UUID | None, db: Session) -> int:
    """Count the activities whose retained file is that of a lap swim, theirs or of a leg without one, not read yet.

    Args:
        after: Count the activities after this id; ``None`` from the first.
        db: Database session.

    Returns:
        How many there are.
    """
    return activity_crud.count_lap_swims_without_lengths_after(after, db)


def list_ids_of_lap_swims_without_lengths_after(after: uuid.UUID | None, limit: int, db: Session) -> list[uuid.UUID]:
    """List the activities :func:`count_lap_swims_without_lengths_after` counts, in id order after a position.

    Args:
        after: List the activities after this id; ``None`` from the first.
        limit: Maximum number of ids to return.
        db: Database session.

    Returns:
        Up to ``limit`` ids.
    """
    return activity_crud.list_ids_of_lap_swims_without_lengths_after(after, limit, db)


def fill_pool_swims(
    activity_id: uuid.UUID,
    file_id: uuid.UUID,
    swims: Mapping[uuid.UUID, activity_contracts.ActivityCore],
    db: Session,
) -> list[uuid.UUID]:
    """Stage the pool, length count and stroke a retained file records on the lap swims it serves that have none.

    ``version`` does not change, ``updated_at`` moves and no event is published. The caller commits.

    Args:
        activity_id: The activity whose file was read.
        file_id: The file row that was read; nothing is written when the activity references another since.
        swims: What the file yields for each stored lap swim.
        db: Database session.

    Returns:
        The swims that took the values.
    """
    return activity_crud.fill_pool_swims(activity_id, file_id, swims, db)


def count_workout_files_after(after: uuid.UUID | None, db: Session) -> int:
    """Count the activities whose retained file is that of a workout, their own or of a leg without a file of its own.

    Args:
        after: Count the activities after this id; ``None`` from the first.
        db: Database session.

    Returns:
        How many there are.
    """
    return activity_crud.count_workout_files_after(after, db)


def list_ids_with_workout_file_after(after: uuid.UUID | None, limit: int, db: Session) -> list[uuid.UUID]:
    """List the activities :func:`count_workout_files_after` counts, in id order after a position.

    Args:
        after: List the activities after this id; ``None`` from the first.
        limit: Maximum number of ids to return.
        db: Database session.

    Returns:
        Up to ``limit`` ids.
    """
    return activity_crud.list_ids_with_workout_file_after(after, limit, db)


def correct_workout_types(
    user_id: uuid.UUID,
    types: Mapping[uuid.UUID, activity_constants.ActivityType],
    db: Session,
    *,
    source: str,
) -> list[uuid.UUID]:
    """Stage the types a file names on the activities stored as a workout for want of them, with the events of an edit.

    An activity that is no workout any more keeps its type. ``version`` moves. The caller commits.

    Args:
        user_id: The owner.
        types: The type of each activity.
        db: Database session.
        source: Origin label of the events.

    Returns:
        The activities corrected.
    """
    return activity_service.correct_workout_types(user_id, types, db, source=source)


def count_below_analysis_version(analysis_version: int, db: Session) -> int:
    """Count the activities whose analysis version is below the given one, legs included.

    Args:
        analysis_version: The analysis version an activity must be below to be counted.
        db: Database session.

    Returns:
        How many there are.
    """
    return activity_crud.count_below_analysis_version(analysis_version, db)


def list_ids_below_analysis_version(analysis_version: int, limit: int, db: Session) -> list[uuid.UUID]:
    """Return the IDs of the activities whose analysis version is below the given one, legs after everything else.

    Args:
        analysis_version: The analysis version an activity must be below to be listed.
        limit: Maximum number of IDs to return.
        db: Database session.

    Returns:
        Up to ``limit`` IDs: those of activities that are not legs, smallest first, then those of legs.
    """
    return activity_crud.list_ids_below_analysis_version(analysis_version, limit, db)


def stamp_analysis_version(
    activity_id: uuid.UUID, analysis_version: int, file_id: uuid.UUID | None, db: Session
) -> None:
    """Stage the analysis version on an activity whose values were not recomputed, leaving everything else as it is.

    The caller commits.

    Args:
        activity_id: ID of the activity.
        analysis_version: The version to stamp; an activity already at it or above it is left as it is.
        file_id: The file row it referenced when visited; one that references another is left as it is.
        db: Database session.
    """
    activity_crud.stamp_analysis_version(activity_id, analysis_version, file_id, db)


def reset_analysis_version(activity_id: uuid.UUID, db: Session) -> None:
    """Stage an activity as not analysed yet, so the reprocess visits it; the caller commits.

    Args:
        activity_id: ID of the activity.
        db: Database session.
    """
    activity_crud.reset_analysis_version(activity_id, db)


def resolve_readable_parent(
    activity_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
) -> activity_schema.ActivityRead | None:
    """Return the parent activity when an authenticated caller may read it.

    Args:
        activity_id: ID of the activity.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The parent activity when an authenticated caller may read it.
    """
    return activity_child_access_service.resolve_readable_parent(activity_id, requester_user_id, db)


def is_hidden_from(
    activity: activity_schema.ActivityRead, requester_user_id: uuid.UUID | None, *, hide_attr: str
) -> bool:
    """Return whether an activity's ``hide_*`` flag hides something of it from a viewer.

    Args:
        activity: The activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
        hide_attr: Name of the activity's boolean ``hide_*`` flag.

    Returns:
        True when the flag is set and the viewer is not the owner.
    """
    return activity_child_access_service.is_hidden_from(activity, requester_user_id, hide_attr=hide_attr)


def resolve_public_parent(activity_id: uuid.UUID, db: Session) -> activity_schema.ActivityRead | None:
    """Return the parent activity when it is publicly shareable.

    Args:
        activity_id: ID of the activity.
        db: Database session.

    Returns:
        The parent activity when it is publicly shareable.
    """
    return activity_child_access_service.resolve_public_parent(activity_id, db)


def require_visible_owner(user_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> None:
    """Refuse another user's activities when that user is inactive or awaits approval.

    Args:
        user_id: The owner whose activities are requested.
        requester_user_id: The authenticated caller; their own activities are always readable.
        db: Database session.

    Raises:
        NotFoundError: If the owner does not exist, is inactive or awaits approval, so the caller
            cannot tell the three apart.
    """
    activity_service.require_visible_owner(user_id, requester_user_id, db)


def list_visible_followee_ids(requester_user_id: uuid.UUID, db: Session) -> list[uuid.UUID]:
    """Return the accepted followees of a user whose activities may be shown to them.

    Args:
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The requester's accepted-followee ids whose accounts are visible.
    """
    return activity_child_access_service.list_visible_followee_ids(requester_user_id, db)


def select_record_activities(
    owner_ids: Collection[uuid.UUID],
    requester_user_id: uuid.UUID,
    *,
    activity_types: Collection[activity_constants.ActivityType],
    followee_ids: Sequence[uuid.UUID],
    hide_flags: Collection[str],
    detail_days: int | None = None,
) -> Select[*tuple[Any, ...]]:
    """Return a query for the activities that count towards the records of some users, as one viewer may see them.

    Stand-alone activities and legs of the types count, and one hidden from everyone counts for nobody. For another
    viewer only those they may see count, without the ones a set ``hide_*`` flag of those given withholds.

    Args:
        owner_ids: The users whose records they are: the viewer alone, or others only.
        requester_user_id: The authenticated viewer.
        activity_types: The types that count.
        followee_ids: The viewer's followees from :func:`list_visible_followee_ids`; read for another viewer only.
        hide_flags: The ``hide_*`` flags that leave an activity out for another viewer.
        detail_days: Count only the activities inside this detail window, from :func:`get_detail_days`, a leg by the
            start of its multisport activity; ``None`` counts them however old.

    Returns:
        A select of ``activity_id``, ``user_id``, ``start_time``, ``visible_start`` (null when the viewer may not
        learn it, and what orders equal values), ``timezone`` (null when the viewer may not learn it), ``distance``
        and ``elevation_gain``.
    """
    return activity_crud.select_record_activities(
        owner_ids,
        user_is_owner=requester_user_id in owner_ids,
        activity_types=activity_types,
        followee_ids=followee_ids,
        hide_flags=hide_flags,
        started_from=activity_detail_window_service.first_open_instant(detail_days),
    )


def list_top_record_activities(
    rankings: Sequence[tuple[Select[*tuple[Any, ...]], activity_contracts.RecordMeasure]], db: Session, *, limit: int
) -> list[list[activity_contracts.RecordActivity]]:
    """Return the activities with the largest values of several records, in one statement.

    Args:
        rankings: For each record, at least one, its activities from :func:`select_record_activities` and the value it
            ranks.
        db: Database session.
        limit: How many places each record has.

    Returns:
        The activities of each record in the order given, best first; equal values rank the earlier one first.
    """
    return activity_crud.list_top_record_activities(rankings, db, limit=limit)


def list_record_activity_places(
    rankings: Sequence[tuple[Select[*tuple[Any, ...]], activity_contracts.RecordMeasure]],
    activity_ids: Collection[uuid.UUID],
    db: Session,
    *,
    limit: int,
) -> list[list[activity_contracts.RecordActivityPlace]]:
    """Return the places some activities took in several records when they were done, in one statement.

    Args:
        rankings: For each record, at least one, its activities from :func:`select_record_activities` and the value it
            ranks.
        activity_ids: The activities to place; one that does not count for a record takes no place in it.
        db: Database session.
        limit: How many places each record has.

    Returns:
        The places taken in each record, in the order given; an earlier activity with an equal value ranks ahead.
    """
    return activity_crud.list_record_activity_places(rankings, activity_ids, db, limit=limit)


def list_record_activity_history(
    activities: Select[*tuple[Any, ...]],
    measure: activity_contracts.RecordMeasure,
    db: Session,
    *,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
) -> list[activity_contracts.RecordActivity]:
    """Return one keyset slice of the activities that hold a value a record ranks, newest first.

    Args:
        activities: The activities from :func:`select_record_activities`.
        measure: The value the record ranks.
        db: Database session.
        after: The start and id of the last activity of the slice before, or ``None`` for the first slice.
        limit: Maximum number of activities.

    Returns:
        The activities, by start and then id, both descending.
    """
    return activity_crud.list_record_activity_history(activities, measure, db, after=after, limit=limit)


def owns_activity(activity_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> bool:
    """Return whether a user owns an activity.

    Args:
        activity_id: ID of the activity.
        user_id: ID of the user.
        db: Database session.

    Returns:
        Whether a user owns an activity.
    """
    return activity_service.owns_activity(activity_id, user_id, db)


# Derived-artifact maintenance. The thumbnail and geocoding subsystems reach the
# activity row through these. They are system-level operations with no requester
# to authorize, no event and no invariant beyond the payload, so they go straight
# to CRUD. The writes **stage only**: the caller owns the unit of work and decides
# when it is durable, so one call can never end another module's transaction.


def set_thumbnail_key(activity_id: uuid.UUID, key: str | None, db: Session, *, expected_key: str | None = None) -> bool:
    """Stage recording or clearing an activity's stored thumbnail key.

    The caller commits.

    Args:
        activity_id: ID of the activity.
        key: The new storage key, or None to clear it.
        db: Database session.
        expected_key: When given, write only if the activity still holds this key.

    Returns:
        True when the activity exists (and holds ``expected_key`` when given) and was
        updated, False otherwise.
    """
    return activity_crud.set_activity_thumbnail_key(activity_id, key, db, expected_key=expected_key)


def get_thumbnail_key(activity_id: uuid.UUID, db: Session) -> str | None:
    """Return an activity's stored thumbnail key.

    Args:
        activity_id: ID of the activity.
        db: Database session.

    Returns:
        The stored storage key, or None when the activity has none or does not exist.
    """
    return activity_crud.get_activity_thumbnail_key(activity_id, db)


def clear_all_thumbnail_keys(db: Session) -> None:
    """Stage clearing every stored activity thumbnail key.

    The caller commits.

    Args:
        db: Database session.
    """
    activity_crud.clear_all_activity_thumbnail_keys(db)


def list_activities_with_thumbnail(
    db: Session,
    *,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
) -> list[activity_contracts.ActivityThumbnailRef]:
    """Return one bounded page of activity references carrying a stored thumbnail key.

    Args:
        db: Database session.
        after_id: Return only rows with an ID greater than this.
        limit: Maximum number of rows to return.

    Returns:
        One bounded page of activity references carrying a stored thumbnail key.
    """
    return activity_crud.get_activities_with_thumbnail(db, after_id=after_id, limit=limit)


def count_activities_with_thumbnail_after(after_id: uuid.UUID | None, db: Session) -> int:
    """Count the activities carrying a stored thumbnail key, after a position in id order.

    Args:
        after_id: Count only activities with an ID greater than this; ``None`` counts from the first.
        db: Database session.

    Returns:
        The number of such activities.
    """
    return activity_crud.count_activities_with_thumbnail_after(after_id, db)


def list_activities_without_thumbnail(
    db: Session,
    *,
    due_at: datetime,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
) -> list[activity_contracts.ActivityThumbnailRef]:
    """Return one bounded page of activities with no stored thumbnail key that are due an attempt.

    Args:
        db: Database session.
        due_at: Only activities not deferred past this instant are returned.
        after_id: Return only rows with an ID greater than this.
        limit: Maximum number of rows to return.

    Returns:
        One bounded page of activity references that have no stored thumbnail key.
    """
    return activity_crud.get_activities_without_thumbnail(db, due_at=due_at, after_id=after_id, limit=limit)


def defer_thumbnail_attempts(activity_ids: Sequence[uuid.UUID], retry_at: datetime, db: Session) -> None:
    """Stage when activities that did not get a thumbnail may be tried again.

    The caller commits.

    Args:
        activity_ids: Activities to defer.
        retry_at: Earliest time the backfill may try them again.
        db: Database session.
    """
    activity_crud.defer_thumbnail_attempts(activity_ids, retry_at, db)


def list_activities_missing_location(
    db: Session,
    *,
    due_at: datetime,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_EXTERNAL_IO_BATCH_SIZE,
) -> list[activity_contracts.ActivityLocationRef]:
    """Return one id-ordered page of activities with a start point whose location is unresolved and due a lookup.

    Args:
        db: Database session.
        due_at: Only activities due at or before this instant are returned.
        after_id: Return only activities with an id greater than this.
        limit: Maximum number of rows to return.

    Returns:
        One page of activity references whose location is unresolved.
    """
    return activity_crud.get_activities_missing_location(db, due_at=due_at, after_id=after_id, limit=limit)


def get_activity_start_point(activity_id: uuid.UUID, db: Session) -> tuple[float, float] | None:
    """Return where an activity starts.

    Args:
        activity_id: ID of the activity.
        db: Database session.

    Returns:
        The ``(latitude, longitude)`` start point, or None when the activity has none or does not exist.
    """
    return activity_crud.get_activity_start_point(activity_id, db)


def defer_location_lookups(activity_ids: Sequence[uuid.UUID], retry_at: datetime, db: Session) -> None:
    """Stage when activities whose location did not resolve may be looked up again.

    The caller commits.

    Args:
        activity_ids: Activities to defer.
        retry_at: Earliest time the backfill may look them up again.
        db: Database session.
    """
    activity_crud.defer_location_lookups(activity_ids, retry_at, db)


def set_activity_location(
    activity_id: uuid.UUID,
    city: str | None,
    town: str | None,
    country: str | None,
    db: Session,
) -> bool:
    """Stage a reverse-geocoded activity location.

    The caller commits.

    Args:
        activity_id: ID of the activity.
        city: Resolved city, or None.
        town: Resolved town, or None.
        country: Resolved country, or None.
        db: Database session.

    Returns:
        True when the activity existed and was updated.
    """
    return activity_crud.update_activity_location(activity_id, city, town, country, db)


def delete_all_strava_activities(user_id: uuid.UUID, db: Session, *, limit: int) -> int:
    """Delete up to ``limit`` of a user's Strava-sourced activities.

    Emits one ``activity.deleted`` per removed activity so the thumbnail and
    source-file cleanup subscribers reclaim the blobs each one owned. The caller
    commits.

    Args:
        user_id: The owning user id.
        db: Database session.
        limit: The most activities to delete in this call.

    Returns:
        The number of activities deleted; fewer than ``limit`` means none are left.
    """
    return activity_service.delete_all_strava_activities(
        user_id, db, source="api:delete_all_strava_activities", limit=limit
    )


def delete_activities_batch_for_user(user_id: uuid.UUID, limit: int, db: Session) -> int:
    """Delete up to ``limit`` of a user's activities, emitting cleanup events.

    The account-deletion path, repeated until it returns 0. Deleting the user row alone would let the
    database FK cascade remove the activities silently, orphaning every thumbnail and stored source
    file the user ever produced. The caller commits.

    Args:
        user_id: The owning user id.
        limit: The most activities to delete.
        db: Database session.

    Returns:
        The number of activities deleted.
    """
    return activity_service.delete_activities_batch_for_user(user_id, limit, db, source="api:delete_user")


def delete_activities(activity_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session, *, source: str) -> int:
    """Delete some of a user's activities, emitting cleanup events. The caller commits.

    Args:
        activity_ids: The activities to delete; a multisport activity takes its legs with it.
        user_id: The owning user id.
        db: Database session.
        source: The caller recorded on the published events.

    Returns:
        The number of the given activities deleted, legs not counted.
    """
    return activity_service.delete_activities(activity_ids, user_id, db, source=source)


def list_imported_activities(
    activity_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session
) -> list[activity_contracts.ImportedActivity]:
    """List what the review of a bulk import needs to know of some of a user's activities.

    Args:
        activity_ids: The activities; one that is another user's or gone is left out.
        user_id: The owning user id.
        db: Database session.

    Returns:
        The activities found, in no particular order.
    """
    return activity_crud.list_imported_activities(activity_ids, user_id, db)


def list_gear_used_outside(
    gear_ids: Collection[uuid.UUID], activity_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session
) -> set[uuid.UUID]:
    """Return which gear is carried by an activity other than the given ones and their legs.

    Args:
        gear_ids: The gear to look for.
        activity_ids: The activities that do not count, however many.
        user_id: The owning user id.
        db: Database session.

    Returns:
        The gear another activity of the user carries.
    """
    return activity_crud.list_gear_used_outside(gear_ids, activity_ids, user_id, db)


def filter_existing_activity_ids(activity_ids: Sequence[uuid.UUID], db: Session) -> set[uuid.UUID]:
    """Return which of the given activity IDs still have a row.

    Used by storage sweeps to tell a live blob from one whose activity is gone.

    Args:
        activity_ids: The IDs to look up.
        db: Database session.

    Returns:
        The subset of ``activity_ids`` that exist.
    """
    return activity_crud.get_existing_activity_ids(activity_ids, db)


def get_file_ids(activity_ids: Sequence[uuid.UUID], db: Session) -> dict[uuid.UUID, uuid.UUID]:
    """Return the retained source file row each of the given activities references.

    Args:
        activity_ids: The IDs to look up.
        db: Database session.

    Returns:
        The file id by activity id; an activity with no file row, or that does not exist, is absent.
    """
    return activity_crud.get_file_ids(activity_ids, db)


def trim_activity(
    user_id: uuid.UUID,
    activity_id: uuid.UUID,
    window: tuple[int, int] | None,
    parsed: activity_contracts.ActivityCore,
    db: Session,
    *,
    if_match: str,
) -> activity_schema.ActivityRead:
    """Stage the stretch of its recording an activity keeps and the values of its kept samples; the caller commits.

    Args:
        user_id: The owner, who is also the caller.
        activity_id: The activity to trim.
        window: The first and last sample offset to keep, in milliseconds from the recording's start; ``None`` to keep
            all of it.
        parsed: The activity as the analysis computed it from the samples the window keeps.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated activity, in the frame its row stores.

    Raises:
        NotFoundError: When the activity is missing or belongs to another user.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    return activity_service.trim_activity(user_id, activity_id, window, parsed, db, if_match=if_match)


def get_trim_windows(activity_ids: Sequence[uuid.UUID], db: Session) -> dict[uuid.UUID, tuple[int, int]]:
    """Return the stretch of its recording each of the given activities keeps.

    A caller deriving something from activities' samples needs it: the stored samples are offsets from the instant the
    recording began, while a trimmed activity is only the stretch its window keeps.

    Args:
        activity_ids: The IDs to look up.
        db: Database session.

    Returns:
        ``(first kept offset, last kept offset)`` in milliseconds by activity id; an untrimmed activity, or one that
        does not exist, is absent.
    """
    return activity_crud.get_trim_windows(activity_ids, db)


def filter_referenced_file_ids(file_ids: Sequence[uuid.UUID], db: Session) -> set[uuid.UUID]:
    """Return which of the given retained source file rows some activity still references.

    Args:
        file_ids: The file ids to look up.
        db: Database session.

    Returns:
        The subset of ``file_ids`` an activity references.
    """
    return activity_crud.get_referenced_file_ids(file_ids, db)


def set_file_id(activity_id: uuid.UUID, file_id: uuid.UUID, db: Session) -> bool:
    """Stage the retained source file row an activity with no file row references.

    The caller commits.

    Args:
        activity_id: ID of the activity.
        file_id: The retained file row.
        db: Database session.

    Returns:
        ``True`` when the activity exists with no file row and was updated, ``False`` otherwise.
    """
    return activity_crud.set_activity_file_id(activity_id, file_id, db)


def detach_file(activity_ids: Collection[uuid.UUID], file_id: uuid.UUID, db: Session) -> None:
    """Stage the clearing of the file reference of the given activities that reference one file row.

    The caller holds the activities' locks and commits.

    Args:
        activity_ids: The activities.
        file_id: The file row whose references are cleared; a reference to another row stays.
        db: Database session.
    """
    activity_crud.detach_file(activity_ids, file_id, db)


def get_readable_activity(
    activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session
) -> activity_schema.ActivityRead:
    """Return an activity the requester owns or may see, masked as they may see it.

    Args:
        activity_id: The activity to read.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The activity, with its thumbnail URL and the caller's visibility masking applied.

    Raises:
        NotFoundError: When the activity does not exist or is not visible to the caller.
    """
    return activity_service.get_activity(activity_id, requester_user_id, db)


def with_media(
    activity: activity_schema.ActivityRead, requester_user_id: uuid.UUID | None, db: Session
) -> activity_schema.ActivityRead:
    """Set an activity's media as list responses do, empty when it hides its photos from the viewer.

    Args:
        activity: A masked activity the viewer may read, about to be returned to a client.
        requester_user_id: The authenticated caller, or ``None`` for an anonymous viewer.
        db: Database session.

    Returns:
        The same activity, with ``media`` set when it has photos the viewer may see.
    """
    return activity_service.with_media([activity], requester_user_id, db)[0]


def get_public_activity(activity_id: uuid.UUID, db: Session) -> activity_schema.ActivityRead:
    """Return a publicly shared activity, masked as an anonymous viewer may see it apart from its owner's id.

    The owner's id stays for the caller's own checks; answer with :func:`for_anonymous_viewer` of it.

    Args:
        activity_id: The activity to read.
        db: Database session.

    Returns:
        The activity.

    Raises:
        NotFoundError: When the activity does not exist or is not publicly shareable.
    """
    return activity_service.get_public_activity(activity_id, db)


def as_served(
    activity: activity_schema.ActivityRead, *, first_retained_offset_ms: int | None = None
) -> activity_schema.ActivityRead:
    """Return an activity in the frame it is served in, with its trim window cut into the recording.

    For a caller that pairs the activity with what its reads serve: the samples of a trimmed activity are its kept
    stretch and their offsets count from its first sample, so the activity has to start there too.

    Args:
        activity: The activity, in the frame its row stores.
        first_retained_offset_ms: The first sample offset the trim actually keeps. When omitted, the stored bound is
            used, as it is normalized for every newly written trim.

    Returns:
        The activity itself when it is not trimmed, else a copy with its start moved.
    """
    return activity_serializers.as_served(activity, first_retained_offset_ms=first_retained_offset_ms)


def for_anonymous_viewer(activity: activity_schema.ActivityRead) -> activity_schema.ActivityRead:
    """Return a copy of a shared activity without the id of the account that owns it.

    Args:
        activity: The activity, masked for an anonymous viewer.

    Returns:
        The copy, with ``user_id`` cleared.
    """
    return activity_serializers.for_anonymous_viewer(activity)


def list_legs_for_activity(
    activity: activity_schema.ActivityRead, requester_user_id: uuid.UUID | None, db: Session
) -> activity_schema.ActivityPage:
    """Return the first page of the legs of an activity the viewer may already see.

    Args:
        activity: The parent activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
        db: Database session.

    Returns:
        The page envelope, empty for an activity with no legs.
    """
    return activity_service.list_legs_for_activity(activity, requester_user_id, db)


def shutdown_bulk_edit_pool() -> None:
    """Stop the in-process pool bulk activity edits run on, without waiting for them."""
    activity_bulk_edit_job_service.shutdown_pool()


def read_bulk_edit_job(
    job: core_job_status.JobRef, state: StateProvider
) -> activity_schema.ActivitiesBulkEditStatus | None:
    """Read the bulk edit a job reference names.

    Args:
        job: The job's reference.
        state: The platform state provider.

    Returns:
        The edit's status, or ``None`` when its record has expired or belongs to a later edit.
    """
    stored = bulk_edit_state_store.ActivityBulkEditStateStore(state).read_job(job)
    if stored is None:
        return None
    current, edit_state = stored
    return activity_schema.ActivitiesBulkEditStatus.model_validate({**current.envelope(), "status": edit_state.status})


def touch_activity(activity_id: uuid.UUID, db: Session) -> None:
    """Stamp an activity's ``updated_at`` after a change to what its owner reads, such as its media.

    Leaves ``version`` alone: the change is not an edit of the activity.

    Args:
        activity_id: The activity that changed.
        db: Database session; the caller commits.
    """
    activity_crud.touch_activity(activity_id, db)


def list_changed_activities(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[activity_schema.ActivityRead]:
    """List the user's activities changed after a position, as the owner reads them.

    Args:
        user_id: The owner.
        after: Return activities strictly after this ``(updated_at, id)``; None from the first.
        until: Return only activities changed before this instant.
        limit: The most activities to return.
        db: Database session.

    Returns:
        The activities in ``(updated_at, id)`` order, each with its thumbnail URL and media.
    """
    return activity_service.list_changed_activities(user_id, after, until, limit, db)


def list_deleted_file_ids(
    since: datetime, after: core_sync.Position | None, limit: int, db: Session
) -> list[tuple[core_sync.Position, uuid.UUID]]:
    """List the retained files the activities deleted since an instant referenced, a tombstone at a time.

    Args:
        since: Return the deletions at or after this instant.
        after: Return deletions strictly after this ``(deleted_at, id)``; None from the first.
        limit: The most deletions to return.
        db: Database session.

    Returns:
        Each deletion's ``(deleted_at, id)`` and file, in that order; a file shared by deleted activities repeats.
    """
    return activity_crud.list_deleted_file_ids(since, after, limit, db)


def list_activity_deletions(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[core_sync.Deletion]:
    """List the user's deleted activities after a position.

    Args:
        user_id: The owner.
        after: Return deletions strictly after this ``(deleted_at, id)``; None from the first.
        until: Return only deletions before this instant.
        limit: The most deletions to return.
        db: Database session.

    Returns:
        The deletions in ``(deleted_at, id)`` order.
    """
    return activity_crud.get_activity_deletions(user_id, after, until, limit, db)


def list_day_refs(
    user_id: uuid.UUID,
    db: Session,
    *,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
) -> list[activity_contracts.ActivityDayRef]:
    """Return one id-ordered page of a user's activities with the day each started on, multisport ones excepted.

    Threshold detection reads which day each stand-alone activity and leg took place on. An activity hidden from
    everyone, or that its owner leaves out of the detected thresholds, is left out.

    Args:
        user_id: The owner.
        db: Database session.
        after_id: Return only activities with an id greater than this.
        limit: Maximum number of rows to return.

    Returns:
        Each activity's id, type, local start date and heart-rate source, and whether it is a leg.
    """
    return activity_crud.list_day_refs(user_id, db, after_id=after_id, limit=limit)


def list_calorie_inputs(
    user_id: uuid.UUID,
    db: Session,
    *,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
    activity_ids: Collection[uuid.UUID] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[activity_contracts.CaloriesInputs]:
    """Return one id-ordered page of a user's activities whose calories are not recorded, multisport ones excepted.

    Args:
        user_id: The owner.
        db: Database session.
        after_id: Return only activities with an id greater than this.
        limit: Maximum number of rows to return.
        activity_ids: Return only these activities.
        start_date: Return only activities that started on or after this local date.
        end_date: Return only activities that started before this local date.

    Returns:
        What estimating each activity's calories reads of it.
    """
    return activity_crud.list_calorie_inputs(
        user_id,
        db,
        after_id=after_id,
        limit=limit,
        activity_ids=activity_ids,
        start_date=start_date,
        end_date=end_date,
    )


def list_training_load_inputs(
    user_id: uuid.UUID,
    db: Session,
    *,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
    activity_ids: Collection[uuid.UUID] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    exclude_hidden: bool = False,
) -> list[activity_contracts.TrainingLoadInputs]:
    """Return one id-ordered page of a user's activities with what their training load reads, multisport ones excepted.

    Args:
        user_id: The owner.
        db: Database session.
        after_id: Return only activities with an id greater than this.
        limit: Maximum number of rows to return.
        activity_ids: Return only these activities.
        start_date: Return only activities that started on or after this local date.
        end_date: Return only activities that started on or before this local date.
        exclude_hidden: When True, activities hidden from everyone are left out.

    Returns:
        What each activity's training load reads of it.
    """
    return activity_crud.list_training_load_inputs(
        user_id,
        db,
        after_id=after_id,
        limit=limit,
        activity_ids=activity_ids,
        start_date=start_date,
        end_date=end_date,
        exclude_hidden=exclude_hidden,
    )


def write_calories(
    user_id: uuid.UUID,
    values: Mapping[uuid.UUID, tuple[int | None, activity_constants.CaloriesMethod | None]],
    db: Session,
) -> None:
    """Stage the calories of a user's activities and the method that gave them; recorded calories are kept.

    The caller commits.

    Args:
        user_id: The owner.
        values: The calories and their method of each activity, ``(None, None)`` for none.
        db: Database session.
    """
    activity_crud.write_calories(user_id, values, db)


def add_up_multisport_calories(
    user_id: uuid.UUID, db: Session, *, parent_ids: Collection[uuid.UUID] | None = None
) -> None:
    """Stage on a user's multisport activities the sum of their legs' calories; the caller commits.

    Args:
        user_id: The owner.
        db: Database session.
        parent_ids: Add up only these multisport activities, or every one the user has.
    """
    activity_crud.add_up_multisport_calories(user_id, db, parent_ids=parent_ids)


def get_detail_days(user_id: uuid.UUID, db: Session) -> int | None:
    """Return the detail window of an account, for what sends the detail of many of its activities at once.

    Args:
        user_id: The account.
        db: Database session.

    Returns:
        How many days back the account sees detail, or ``None`` when nothing limits it.
    """
    return activity_detail_window_service.get_detail_days(user_id, db)


def is_outside_detail_window(start: datetime, detail_days: int | None) -> bool:
    """Return whether an activity's start is outside the window :func:`get_detail_days` gave.

    Args:
        start: The stored start of the activity, or of the multisport activity a leg belongs to.
        detail_days: How many days back detail is seen, or ``None`` without a limit.

    Returns:
        True when the activity is older than the window.
    """
    return activity_detail_window_service.is_outside(start, detail_days)


def get_locked_detail_days(activity_id: uuid.UUID, db: Session) -> int | None:
    """Return the detail window an activity is outside of, for what sends detail to a user.

    Args:
        activity_id: The activity.
        db: Database session.

    Returns:
        How many days back its owner's account sees detail when the activity is older, or ``None`` when its detail is
        served. Only the owner may read the number: it bounds a start the owner may hide.
    """
    return activity_detail_window_service.get_locked_detail_days(activity_id, db)


def list_locked_activity_ids(activity_ids: Collection[uuid.UUID], db: Session) -> set[uuid.UUID]:
    """Return which of several activities are outside the detail window of their owner.

    Args:
        activity_ids: The activities.
        db: Database session.

    Returns:
        The ids of those whose detail is not served.
    """
    return activity_detail_window_service.list_locked_activity_ids(activity_ids, db)


def is_original_file_locked(activity_id: uuid.UUID, db: Session) -> bool:
    """Return whether the original file of an activity holds an activity outside its owner's detail window.

    Args:
        activity_id: An activity with an original file.
        db: Database session.

    Returns:
        True when any activity of the file is outside the window.
    """
    return activity_detail_window_service.is_original_file_locked(activity_id, db)


def select_activity_ids_of_user(user_id: uuid.UUID) -> Select[uuid.UUID]:
    """Return a query for the ids of a user's activities, for a caller to filter with.

    Args:
        user_id: The owner.

    Returns:
        A select of activity ids.
    """
    return activity_crud.select_activity_ids_of_user(user_id)


def list_activity_owner_ids(
    db: Session, *, after_id: uuid.UUID | None = None, limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE
) -> list[uuid.UUID]:
    """Return one id-ordered page of the users who have activities.

    Args:
        db: Database session.
        after_id: Return only users with an id greater than this.
        limit: Maximum number of ids to return.

    Returns:
        The users' ids.
    """
    return activity_crud.list_activity_owner_ids(db, after_id=after_id, limit=limit)
