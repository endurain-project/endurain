"""Application-layer orchestration for records and best efforts.

Declares which stored efforts and activity values hold which place and who sees them. The activities that count come
from the activity module's query, which holds the visibility rule, and the stored efforts from the streams module,
joined to that query. An activity's own page is served through the shared child collection seam, which owns the access
gate, the owner's detail limit and the field masks.
"""

import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Select
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.pagination as core_pagination
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_best_efforts.constants as activity_best_efforts_constants
import modules.activities.activity_best_efforts.schema as activity_best_efforts_schema
import modules.activities.activity_best_efforts.serializers as activity_best_efforts_serializers
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.integration_service as activity_streams_integration

_Kind = activity_best_efforts_constants.RecordKind
_PLACES = activity_best_efforts_constants.RECORD_PLACES
_HIDE_FLAGS = activity_best_efforts_constants.HIDE_FLAGS_BY_KIND
_MEASURES = activity_best_efforts_constants.MEASURE_BY_KIND
_SPECS = activity_best_efforts_constants.RECORD_SPECS

#: Where an effort lies in its activity, which with the effort's length says how fast or strong it was.
_OFFSET_FIELDS = ("start_offset_seconds", "end_offset_seconds")

#: The fields of an activity's row that each of its ``hide_*`` flags withholds from a non-owner, by the row's kind.
#: A record of a whole activity is listed for its owner only, so nothing of it is masked.
_ROW_FIELDS_BY_KIND: dict[activity_best_efforts_constants.RecordKind, dict[str, tuple[str, ...]]] = {
    _Kind.FASTEST_DISTANCE: dict.fromkeys(_HIDE_FLAGS[_Kind.FASTEST_DISTANCE], ("elapsed_seconds", *_OFFSET_FIELDS)),
    _Kind.BEST_POWER: dict.fromkeys(_HIDE_FLAGS[_Kind.BEST_POWER], ("average_power_watts", *_OFFSET_FIELDS)),
}


def list_activity_best_efforts(
    activity_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_CHILD_NUM_RECORDS,
) -> activity_best_efforts_schema.ActivityBestEffortsPage:
    """Return one page of an activity's best efforts for an authenticated caller.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty when the activity has none for this caller or its detail is locked.

    Raises:
        NotFoundError: When the activity does not exist or is not visible to the caller, indistinguishable on
            purpose so the endpoint cannot be used to probe which activities exist.
    """
    activity = activity_integration.resolve_readable_parent(activity_id, requester_user_id, db)
    if activity is None:
        raise core_exceptions.NotFoundError("Activity not found")
    return list_for_activity(
        activity,
        requester_user_id,
        db,
        detail_locked=activity_integration.get_locked_detail_days(activity.id, db) is not None,
        page_number=page_number,
        num_records=num_records,
    )


def list_for_activity(
    activity: activity_schema.ActivityRead,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    detail_locked: bool,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_CHILD_NUM_RECORDS,
) -> activity_best_efforts_schema.ActivityBestEffortsPage:
    """Return one page of an activity's best efforts for a viewer who may already see the activity.

    Args:
        activity: The activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer.
        db: Database session.
        detail_locked: Whether the activity is outside its owner's detail window.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty when the activity has none for this viewer or its detail is locked.
    """
    rows = _activity_rows(activity, requester_user_id, db)

    def fetch(
        activity_id: uuid.UUID, db: Session, *, page_number: int, num_records: int
    ) -> list[activity_best_efforts_schema.ActivityBestEffortRead]:
        """Return one page of the rows built for this viewer.

        Args:
            activity_id: The activity the rows are of.
            db: Database session.
            page_number: 1-based page number.
            num_records: Page size.

        Returns:
            The rows of the page.
        """
        start = (page_number - 1) * num_records
        return rows[start : start + num_records]

    collection = activity_integration.ChildCollection(
        name="best efforts",
        hide_attr=None,
        fetch=fetch,
        count=lambda _activity_id, _db: len(rows),
        build=activity_best_efforts_schema.ActivityBestEffortsPage.build,
        fields_by_hide_flag={"hide_start_time": ("activity_start_at",), "hide_location": ("timezone",)},
        row_fields_by_hide_flag=lambda row: _ROW_FIELDS_BY_KIND.get(_SPECS[row.record_type].kind, {}),
    )
    return collection.list_for_activity(
        activity,
        requester_user_id,
        db,
        detail_locked=detail_locked,
        page_number=page_number,
        num_records=num_records,
    )


def read_user_records(
    user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    sport: activity_best_efforts_constants.RecordSport,
) -> activity_best_efforts_schema.UserRecordsRead:
    """Return the records of one sport of a user, as the caller may see them.

    Args:
        user_id: The user whose records they are.
        requester_user_id: The authenticated caller.
        db: Database session.
        sport: The sport.

    Returns:
        Every record of the sport in catalogue order, each with the efforts that hold its places among the activities
        the caller may see; a record can have none.

    Raises:
        NotFoundError: When the user does not exist, is inactive or awaits approval.
    """
    activity_integration.require_visible_owner(user_id, requester_user_id, db)
    is_owner = user_id == requester_user_id
    followee_ids = [] if is_owner else activity_integration.list_visible_followee_ids(requester_user_id, db)
    specs = [spec for spec in _SPECS.values() if spec.sport is sport]
    places: dict[activity_best_efforts_constants.RecordType, list[activity_best_efforts_schema.BestEffortRead]] = {
        spec.record_type: [] for spec in specs
    }

    by_effort = {spec.effort: spec for spec in specs if spec.effort is not None}
    selections = _effort_selections(specs, user_id, requester_user_id, followee_ids=followee_ids)
    for effort in activity_streams_integration.list_top_best_efforts(selections, db, limit=_PLACES):
        spec = by_effort[effort.kind]
        places[spec.record_type].append(activity_best_efforts_serializers.to_effort_read(spec, effort))

    whole = [spec for spec in specs if spec.kind in _MEASURES]
    rankings = [
        (
            _select_activities(spec, user_id, requester_user_id, followee_ids=followee_ids),
            _MEASURES[spec.kind],
        )
        for spec in whole
    ]
    ranked = activity_integration.list_top_record_activities(rankings, db, limit=_PLACES)
    for spec, activities in zip(whole, ranked, strict=True):
        places[spec.record_type] = [
            activity_best_efforts_serializers.to_effort_read(spec, activity) for activity in activities
        ]

    return activity_best_efforts_schema.UserRecordsRead(
        records=[
            activity_best_efforts_schema.RecordRead(record_type=record_type, efforts=efforts)
            for record_type, efforts in places.items()
        ]
    )


def list_user_best_efforts(
    user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    record_type: activity_best_efforts_constants.RecordType,
    cursor: str | None = None,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
) -> activity_best_efforts_schema.BestEffortHistoryPage:
    """Return one slice of the efforts of a user for one record, newest activity first.

    The owner's detail limit leaves out the activities older than it, for every caller. For a caller who is not the
    owner, an activity that hides its start time is left out too: its place in the list would give the start away.

    Args:
        user_id: The user whose efforts they are.
        requester_user_id: The authenticated caller.
        db: Database session.
        record_type: The record.
        cursor: ``next_cursor`` of the slice before; ``None`` for the first one.
        num_records: Page size.

    Returns:
        The slice, the cursor of the next one and, to the owner, how many days back their account sees detail.

    Raises:
        NotFoundError: When the user does not exist, is inactive or awaits approval.
        InvalidInputError: When the cursor is not one this server issued.
    """
    activity_integration.require_visible_owner(user_id, requester_user_id, db)
    is_owner = user_id == requester_user_id
    after = None if cursor is None else core_pagination.decode_uuid_cursor(cursor)
    detail_days = activity_integration.get_detail_days(user_id, db)
    spec = _SPECS[record_type]
    activities = _select_activities(
        spec,
        user_id,
        requester_user_id,
        followee_ids=[] if is_owner else activity_integration.list_visible_followee_ids(requester_user_id, db),
        hide_flags=(*_HIDE_FLAGS[spec.kind], "hide_start_time"),
        detail_days=detail_days,
    )

    found: Sequence[activity_streams_contracts.ActivityBestEffort | activity_contracts.RecordActivity]
    if spec.effort is not None and spec.believable_value is not None:
        found = activity_streams_integration.list_best_effort_history(
            activity_streams_contracts.BestEffortSelection(activities, {spec.effort: spec.believable_value}),
            db,
            after=after,
            limit=num_records + 1,
        )
    else:
        found = activity_integration.list_record_activity_history(
            activities, _MEASURES[spec.kind], db, after=after, limit=num_records + 1
        )

    page = found[:num_records]
    return activity_best_efforts_schema.BestEffortHistoryPage(
        items=[activity_best_efforts_serializers.to_effort_read(spec, effort) for effort in page],
        num_records=num_records,
        next_cursor=(
            core_pagination.encode_cursor(page[-1].start_time, page[-1].activity_id)
            if len(found) > num_records
            else None
        ),
        detail_days=detail_days if is_owner else None,
    )


def _select_activities(
    spec: activity_best_efforts_constants.RecordSpec,
    owner_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    *,
    followee_ids: Sequence[uuid.UUID],
    hide_flags: tuple[str, ...] | None = None,
    detail_days: int | None = None,
    started_before: tuple[datetime, uuid.UUID] | None = None,
) -> Select[*tuple[Any, ...]]:
    """Return the query for the activities that count for a record, as one viewer may see them.

    Args:
        spec: The record.
        owner_id: The user whose record it is.
        requester_user_id: The authenticated viewer.
        followee_ids: The viewer's followees, for a viewer who is not the owner.
        hide_flags: The flags that leave an activity out for another viewer; those of the record's kind when ``None``.
        detail_days: Count only the activities inside this detail window; ``None`` counts them however old.
        started_before: Count only activities that started before this start and id; ``None`` counts all.

    Returns:
        The query.
    """
    return activity_integration.select_record_activities(
        owner_id,
        requester_user_id,
        activity_types=spec.qualifying_types,
        followee_ids=followee_ids,
        hide_flags=_HIDE_FLAGS[spec.kind] if hide_flags is None else hide_flags,
        detail_days=detail_days,
        started_before=started_before,
    )


def _effort_selections(
    specs: Iterable[activity_best_efforts_constants.RecordSpec],
    owner_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    *,
    followee_ids: Sequence[uuid.UUID],
    started_before: tuple[datetime, uuid.UUID] | None = None,
) -> list[activity_streams_contracts.BestEffortSelection]:
    """Group the records that read an effort by the activities that count for them.

    Args:
        specs: The records; those of a whole activity are passed over.
        owner_id: The user whose records they are.
        requester_user_id: The authenticated viewer.
        followee_ids: The viewer's followees, for a viewer who is not the owner.
        started_before: Count only activities that started before this start and id; ``None`` counts all.

    Returns:
        One selection for each set of qualifying types and hide flags, with the believable value of its efforts.
    """
    grouped: dict[
        tuple[frozenset[activity_constants.ActivityType], activity_best_efforts_constants.RecordKind],
        tuple[activity_best_efforts_constants.RecordSpec, dict[activity_streams_constants.EffortKind, float]],
    ] = {}
    for spec in specs:
        if spec.effort is None or spec.believable_value is None:
            continue
        _, believable = grouped.setdefault((spec.qualifying_types, spec.kind), (spec, {}))
        believable[spec.effort] = spec.believable_value
    return [
        activity_streams_contracts.BestEffortSelection(
            _select_activities(
                spec, owner_id, requester_user_id, followee_ids=followee_ids, started_before=started_before
            ),
            believable,
        )
        for spec, believable in grouped.values()
    ]


def _activity_rows(
    activity: activity_schema.ActivityRead, requester_user_id: uuid.UUID, db: Session
) -> list[activity_best_efforts_schema.ActivityBestEffortRead]:
    """Build the rows of an activity's page for a viewer, before the activity's flags are applied to them.

    The believable efforts of the activity are listed for every viewer. Its owner also learns the place each took when
    it was set, and which records of a whole activity it took a place in. A hidden activity has no place in any.

    Args:
        activity: The activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer.
        db: Database session.

    Returns:
        The rows in catalogue order.
    """
    specs = [spec for spec in _SPECS.values() if activity.activity_type in spec.qualifying_types]
    by_effort = {spec.effort: spec for spec in specs if spec.effort is not None}
    efforts = {
        by_effort[effort.kind].record_type: effort
        for effort in activity_streams_integration.list_best_efforts(
            activity.id,
            {
                spec.effort: spec.believable_value
                for spec in specs
                if spec.effort is not None and spec.believable_value is not None
            },
            db,
        )
    }
    ranks: dict[activity_best_efforts_constants.RecordType, int] = {}
    wholes: dict[activity_best_efforts_constants.RecordType, int] = {}
    # A start is only masked from a viewer who is not the owner, so the owner's is always there.
    if activity.user_id == requester_user_id and not activity.is_hidden and activity.start_time is not None:
        before = (activity.start_time, activity.id)
        ranks = _effort_ranks(efforts, requester_user_id, db, before=before)
        wholes = _whole_activity_values(specs, activity)
        ranks |= _whole_activity_ranks(wholes, requester_user_id, db, before=before)

    rows = []
    for spec in specs:
        rank = ranks.get(spec.record_type)
        if (effort := efforts.get(spec.record_type)) is not None:
            rows.append(
                activity_best_efforts_serializers.to_activity_effort_read(
                    spec,
                    effort.value,
                    activity_id=activity.id,
                    start_time=activity.start_time,
                    timezone=activity.timezone,
                    rank_when_set=rank,
                    start_offset_ms=effort.start_offset_ms,
                    end_offset_ms=effort.end_offset_ms,
                )
            )
        elif spec.record_type in wholes and rank is not None:
            rows.append(
                activity_best_efforts_serializers.to_activity_effort_read(
                    spec,
                    wholes[spec.record_type],
                    activity_id=activity.id,
                    start_time=activity.start_time,
                    timezone=activity.timezone,
                    rank_when_set=rank,
                )
            )
    return rows


def _place(better: int) -> int | None:
    """Return the place behind some better ones, when it is one a record has.

    Args:
        better: How many rank ahead.

    Returns:
        The place, or ``None`` when it is after the last.
    """
    return better + 1 if better < _PLACES else None


def _effort_ranks(
    efforts: Mapping[activity_best_efforts_constants.RecordType, activity_streams_contracts.BestEffort],
    owner_id: uuid.UUID,
    db: Session,
    *,
    before: tuple[datetime, uuid.UUID],
) -> dict[activity_best_efforts_constants.RecordType, int]:
    """Return the places an activity's efforts took among its owner's, up to the activity.

    An earlier effort as good as this one ranks ahead of it.

    Args:
        efforts: The activity's believable efforts by record.
        owner_id: The activity's owner.
        db: Database session.
        before: The activity's start and id.

    Returns:
        The place of each effort that took one.
    """
    specs = [_SPECS[record_type] for record_type in efforts]
    selections = _effort_selections(specs, owner_id, owner_id, followee_ids=[], started_before=before)
    better = activity_streams_integration.count_best_efforts_reaching(
        {effort.kind: effort.value for effort in efforts.values()}, selections, db
    )
    return {
        record_type: rank
        for record_type, effort in efforts.items()
        if (rank := _place(better[effort.kind])) is not None
    }


def _whole_activity_values(
    specs: Iterable[activity_best_efforts_constants.RecordSpec], activity: activity_schema.ActivityRead
) -> dict[activity_best_efforts_constants.RecordType, int]:
    """Return the values an activity holds for the records of a whole activity.

    Args:
        specs: The records the activity qualifies for.
        activity: The activity.

    Returns:
        The value of each record the activity has one above zero for.
    """
    values = {}
    for spec in specs:
        if spec.kind in _MEASURES:
            value = getattr(activity, _MEASURES[spec.kind].value)
            if value:
                values[spec.record_type] = value
    return values


def _whole_activity_ranks(
    values: Mapping[activity_best_efforts_constants.RecordType, int],
    owner_id: uuid.UUID,
    db: Session,
    *,
    before: tuple[datetime, uuid.UUID],
) -> dict[activity_best_efforts_constants.RecordType, int]:
    """Return the places an activity took among its owner's in the records of a whole activity, up to the activity.

    Args:
        values: The activity's value for each record.
        owner_id: The activity's owner.
        db: Database session.
        before: The activity's start and id.

    Returns:
        The place of each record the activity took one in.
    """
    if not values:
        return {}
    rankings = []
    for record_type, value in values.items():
        spec = _SPECS[record_type]
        activities = _select_activities(spec, owner_id, owner_id, followee_ids=[], started_before=before)
        rankings.append((activities, _MEASURES[spec.kind], value))
    better = activity_integration.count_record_activities_reaching(rankings, db)
    return {
        record_type: rank
        for record_type, number in zip(values, better, strict=True)
        if (rank := _place(number)) is not None
    }
