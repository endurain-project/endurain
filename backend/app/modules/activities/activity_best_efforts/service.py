"""Application-layer orchestration for records and best efforts.

Declares which stored efforts and activity values hold which place and who sees them. The activities that count come
from the activity module's query, which holds the visibility rule, and the stored efforts from the streams module,
joined to that query. An activity's own page is served through the shared child collection seam, which owns the access
gate, the owner's detail limit and the field masks.
"""

import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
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
import modules.activities.activity_thumbnail.integration_service as activity_thumbnail_integration

_Kind = activity_best_efforts_constants.RecordKind
_PLACES = activity_best_efforts_constants.RECORD_PLACES
_HIDE_FLAGS = activity_best_efforts_constants.HIDE_FLAGS_BY_KIND
_MEASURES = activity_best_efforts_constants.MEASURE_BY_KIND
_SPECS = activity_best_efforts_constants.RECORD_SPECS

#: Where an effort lies in its activity, which with the effort's length says how fast or strong it was.
_OFFSET_FIELDS = ("start_offset_seconds", "end_offset_seconds")

#: The flags that leave an activity out where its place among others would give its start away.
_START_FLAGS = ("hide_start_time",)

#: The order of an activity's places that are equally good, by what the record ranks.
_HEADLINE_ORDER = (_Kind.FASTEST_DISTANCE, _Kind.LONGEST_DISTANCE, _Kind.MOST_ELEVATION, _Kind.BEST_POWER)

#: The fields of an activity's row that each of its ``hide_*`` flags withholds from a non-owner, by the row's kind.
#: A record of a whole activity is listed only with a place, which an activity that hides the value never takes.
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
    places: dict[activity_constants.RecordType, list[activity_best_efforts_schema.BestEffortRead]] = {
        spec.record_type: [] for spec in specs
    }

    by_effort = {spec.effort: spec for spec in specs if spec.effort is not None}
    selections, _ = _effort_selections(specs, [user_id], requester_user_id, followee_ids=followee_ids)
    for effort in activity_streams_integration.list_top_best_efforts(selections, db, limit=_PLACES):
        spec = by_effort[effort.kind]
        places[spec.record_type].append(activity_best_efforts_serializers.to_effort_read(spec, effort))

    whole = [spec for spec in specs if spec.kind in _MEASURES]
    rankings = [
        (
            _select_activities(spec, [user_id], requester_user_id, followee_ids=followee_ids),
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
    record_type: activity_constants.RecordType,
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
        [user_id],
        requester_user_id,
        followee_ids=[] if is_owner else activity_integration.list_visible_followee_ids(requester_user_id, db),
        also_hidden_by=_START_FLAGS,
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
    owner_ids: Collection[uuid.UUID],
    requester_user_id: uuid.UUID,
    *,
    followee_ids: Sequence[uuid.UUID],
    also_hidden_by: tuple[str, ...] = (),
    detail_days: int | None = None,
) -> Select[*tuple[Any, ...]]:
    """Return the query for the activities that count for a record, as one viewer may see them.

    Args:
        spec: The record.
        owner_ids: The users whose record it is: the viewer alone, or others only.
        requester_user_id: The authenticated viewer.
        followee_ids: The viewer's followees, for a viewer who is not the owner.
        also_hidden_by: The flags that leave an activity out for another viewer, besides those of the record's kind.
        detail_days: Count only the activities inside this detail window; ``None`` counts them however old.

    Returns:
        The query.
    """
    return activity_integration.select_record_activities(
        owner_ids,
        requester_user_id,
        activity_types=spec.qualifying_types,
        followee_ids=followee_ids,
        hide_flags=(*_HIDE_FLAGS[spec.kind], *also_hidden_by),
        detail_days=detail_days,
    )


def _effort_selections(
    specs: Iterable[activity_best_efforts_constants.RecordSpec],
    owner_ids: Collection[uuid.UUID],
    requester_user_id: uuid.UUID,
    *,
    followee_ids: Sequence[uuid.UUID],
    also_hidden_by: tuple[str, ...] = (),
) -> tuple[
    list[activity_streams_contracts.BestEffortSelection],
    list[dict[activity_streams_constants.EffortKind, activity_best_efforts_constants.RecordSpec]],
]:
    """Group the records that read an effort by the activities that count for them.

    Args:
        specs: The records; those of a whole activity are passed over.
        owner_ids: The users whose records they are: the viewer alone, or others only.
        requester_user_id: The authenticated viewer.
        followee_ids: The viewer's followees, for a viewer who is not the owner.
        also_hidden_by: The flags that leave an activity out for another viewer, besides those of the record's kind.

    Returns:
        One selection for each set of qualifying types and hide flags, with the believable value of its efforts, and
        for each selection the record that reads each of its efforts.
    """
    grouped: dict[
        tuple[frozenset[activity_constants.ActivityType], activity_best_efforts_constants.RecordKind],
        dict[activity_streams_constants.EffortKind, activity_best_efforts_constants.RecordSpec],
    ] = {}
    for spec in specs:
        if spec.effort is not None:
            grouped.setdefault((spec.qualifying_types, spec.kind), {})[spec.effort] = spec
    selections = [
        activity_streams_contracts.BestEffortSelection(
            _select_activities(
                next(iter(by_effort.values())),
                owner_ids,
                requester_user_id,
                followee_ids=followee_ids,
                also_hidden_by=also_hidden_by,
            ),
            {effort: spec.believable_value for effort, spec in by_effort.items() if spec.believable_value is not None},
        )
        for by_effort in grouped.values()
    ]
    return selections, list(grouped.values())


def _activity_rows(
    activity: activity_schema.ActivityRead, requester_user_id: uuid.UUID, db: Session
) -> list[activity_best_efforts_schema.ActivityBestEffortRead]:
    """Build the rows of an activity's page for a viewer, before the activity's flags are applied to them.

    The believable efforts of the activity are listed, with the place each took for this viewer when it was set, and
    the records of a whole activity it took a place in.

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
    places = {place.spec.record_type: place for place in _places_of([activity], requester_user_id, db)}

    rows = []
    for spec in specs:
        effort, place = efforts.get(spec.record_type), places.get(spec.record_type)
        value = effort.value if effort is not None else place.value if place is not None else None
        if value is not None:
            rows.append(
                activity_best_efforts_serializers.to_activity_effort_read(
                    spec,
                    value,
                    activity_id=activity.id,
                    start_time=activity.start_time,
                    timezone=activity.timezone,
                    rank_when_set=None if place is None else place.place,
                    start_offset_ms=None if effort is None else effort.start_offset_ms,
                    end_offset_ms=None if effort is None else effort.end_offset_ms,
                )
            )
    return rows


@dataclass(frozen=True, slots=True)
class _Place:
    """The place an activity took in a record when it was done.

    Attributes:
        activity_id: The activity.
        spec: The record.
        value: The seconds, watts or meters ranked.
        place: The place, from 1.
        section_ms: Where the effort starts and ends in the activity; ``None`` for a record of the whole activity.
    """

    activity_id: uuid.UUID
    spec: activity_best_efforts_constants.RecordSpec
    value: float
    place: int
    section_ms: tuple[int, int] | None = None


def records_for_activities(
    activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID, db: Session
) -> dict[uuid.UUID, list[activity_schema.ActivityRecordEmbedded]]:
    """Return the places several activities took in their owners' records, in a constant number of queries.

    A multisport activity has those of its legs, the best one of each record. One whose detail is outside its owner's
    limit has none.

    Args:
        activities: The activities the requester may read.
        requester_user_id: The authenticated viewer.
        db: Database session.

    Returns:
        The places keyed by activity ID, the best first and the longest distance first among equals; an activity that
        took none has no entry.
    """
    parents = [
        activity.id for activity in activities if activity.activity_type is activity_constants.ActivityType.MULTISPORT
    ]
    shown_on = {activity.id: activity.id for activity in activities}
    for parent_id, leg_ids in activity_integration.get_leg_ids_by_parent(parents, db).items():
        shown_on |= dict.fromkeys(leg_ids, parent_id)

    found: dict[uuid.UUID, list[_Place]] = {}
    for place in _places_of(activities, requester_user_id, db, holder_ids=shown_on):
        found.setdefault(shown_on[place.activity_id], []).append(place)
    if not found:
        return {}
    locked = activity_integration.list_locked_activity_ids(found, db)
    best = {
        activity_id: _best_of_each_record(places) for activity_id, places in found.items() if activity_id not in locked
    }
    positions = _thumbnail_positions(activities, best, db)
    return {
        activity_id: [
            activity_best_efforts_serializers.to_embedded_record(
                place.spec,
                place.value,
                place.activity_id,
                place.place,
                section_ms=place.section_ms,
                thumbnail_position=positions.get(place),
            )
            for place in places
        ]
        for activity_id, places in best.items()
    }


def list_newly_beaten_records(activity_id: uuid.UUID, db: Session) -> list[activity_constants.RecordType]:
    """Return the records of its owner that an activity stored just now beat.

    The first effort for a record beats nothing. An activity done longer ago than ``NEW_RECORD_AGE`` has no new record:
    a sync that fetches a history would otherwise announce one for many of its activities.

    Args:
        activity_id: The activity; a multisport activity beat the records its legs did.
        db: Database session.

    Returns:
        The records the activity holds and another activity held or would hold, the one that says the most first.
    """
    activity = activity_integration.get_activity(activity_id, db)
    if (
        activity is None
        or activity.user_id is None
        or activity.start_time is None
        or activity.start_time < datetime.now(UTC) - activity_best_efforts_constants.NEW_RECORD_AGE
    ):
        return []
    taken = records_for_activities([activity], activity.user_id, db).get(activity_id, [])
    own_ids = {activity_id, *activity_integration.get_leg_ids_by_parent([activity_id], db).get(activity_id, ())}
    beaten = {
        record.record_type
        for sport in {_SPECS[record.record_type].sport for record in taken}
        for record in read_user_records(activity.user_id, activity.user_id, db, sport=sport).records
        if record.efforts
        and record.efforts[0].activity_id in own_ids
        and any(effort.activity_id not in own_ids for effort in record.efforts)
    }
    return [record.record_type for record in taken if record.record_type in beaten]


def _thumbnail_positions(
    activities: Sequence[activity_schema.ActivityRead], places: Mapping[uuid.UUID, Sequence[_Place]], db: Session
) -> dict[_Place, tuple[float, float]]:
    """Return where the first place of each activity ends on the thumbnail the viewer is served of it.

    Args:
        activities: The activities, as the viewer is allowed to see them: a hidden map has no thumbnail.
        places: The places of each activity, or of its legs, the one to show first.
        db: Database session.

    Returns:
        The positions by place; a place of a whole activity or that is not on the thumbnail is absent.
    """
    shown = {activity.id for activity in activities if activity.map_thumbnail_path is not None}
    firsts = {activity_id: found[0] for activity_id, found in places.items() if activity_id in shown}
    moments = {
        activity_id: (place.activity_id, place.section_ms[1])
        for activity_id, place in firsts.items()
        if place.section_ms is not None
    }
    located = activity_thumbnail_integration.locate_on_thumbnails(moments, db)
    return {firsts[activity_id]: position for activity_id, position in located.items()}


def _best_of_each_record(places: Sequence[_Place]) -> list[_Place]:
    """Return the best place in each record, the one that says the most first.

    Args:
        places: The places of an activity, or of the legs of a multisport activity.

    Returns:
        At most one place per record.
    """
    best: dict[activity_constants.RecordType, _Place] = {}
    for place in sorted(places, key=_headline_key):
        best.setdefault(place.spec.record_type, place)
    return list(best.values())


def _headline_key(place: _Place) -> tuple[int, int, float, float]:
    """Return the key that sorts an activity's places by which says the most about it.

    Args:
        place: The place.

    Returns:
        The key: the better place, then the kind of record, then the longer distance or window, then the better value:
        a leg that beat an earlier one of its activity took the same place as it.
    """
    kind = place.spec.kind
    value = place.value if kind is _Kind.FASTEST_DISTANCE else -place.value
    return place.place, _HEADLINE_ORDER.index(kind), -(place.spec.target or 0), value


def _places_of(
    activities: Sequence[activity_schema.ActivityRead],
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    holder_ids: Collection[uuid.UUID] | None = None,
) -> list[_Place]:
    """Return the places some activities took when they were done, among what the viewer may see.

    Another viewer's places are counted only among the activities they may see, without those that hide what the record
    ranks or their start: a place tells which activities came before, so a hidden start would show in it. What the
    owner sees and what another viewer sees can therefore differ, and no place tells that there is more to see.

    Args:
        activities: The activities, as the viewer is allowed to see them.
        requester_user_id: The authenticated viewer.
        db: Database session.
        holder_ids: The activities to place, when legs of ``activities`` are placed too; ``activities`` when ``None``.

    Returns:
        The places of the first three, in no particular order.
    """
    types = {activity.activity_type for activity in activities}
    specs = [
        spec
        for spec in _SPECS.values()
        if activity_constants.ActivityType.MULTISPORT in types or not types.isdisjoint(spec.qualifying_types)
    ]
    if not specs:
        return []
    activity_ids = [activity.id for activity in activities] if holder_ids is None else holder_ids
    owner_ids = {activity.user_id for activity in activities if activity.user_id is not None}
    found = []
    if requester_user_id in owner_ids:
        found += _places_among(specs, activity_ids, {requester_user_id}, requester_user_id, db, followee_ids=[])
    if others := owner_ids - {requester_user_id}:
        followee_ids = activity_integration.list_visible_followee_ids(requester_user_id, db)
        found += _places_among(specs, activity_ids, others, requester_user_id, db, followee_ids=followee_ids)
    return found


def _places_among(
    specs: Sequence[activity_best_efforts_constants.RecordSpec],
    activity_ids: Collection[uuid.UUID],
    owner_ids: Collection[uuid.UUID],
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    followee_ids: Sequence[uuid.UUID],
) -> list[_Place]:
    """Return the places some activities took in some records among their owners' activities.

    Args:
        specs: The records.
        activity_ids: The activities to place; those of another owner take none.
        owner_ids: The owners: the viewer alone, or others only.
        requester_user_id: The authenticated viewer.
        db: Database session.
        followee_ids: The viewer's followees, for a viewer who is not the owner.

    Returns:
        The places, in no particular order.
    """
    selections, by_effort = _effort_selections(
        specs, owner_ids, requester_user_id, followee_ids=followee_ids, also_hidden_by=_START_FLAGS
    )
    efforts = activity_streams_integration.list_best_effort_places(selections, activity_ids, db, limit=_PLACES)
    places = [
        _Place(
            effort.activity_id,
            records[effort.kind],
            effort.value,
            effort.place,
            (effort.start_offset_ms, effort.end_offset_ms),
        )
        for records, taken in zip(by_effort, efforts, strict=True)
        for effort in taken
    ]
    whole = [spec for spec in specs if spec.kind in _MEASURES]
    if whole:
        rankings = [
            (
                _select_activities(
                    spec, owner_ids, requester_user_id, followee_ids=followee_ids, also_hidden_by=_START_FLAGS
                ),
                _MEASURES[spec.kind],
            )
            for spec in whole
        ]
        measured = activity_integration.list_record_activity_places(rankings, activity_ids, db, limit=_PLACES)
        places += [
            _Place(activity.activity_id, spec, activity.value, activity.place)
            for spec, taken in zip(whole, measured, strict=True)
            for activity in taken
        ]
    return places
