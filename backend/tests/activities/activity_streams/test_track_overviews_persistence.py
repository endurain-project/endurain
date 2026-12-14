"""Track overviews for the global map, on the real database.

The overview is computed when an activity's samples are stored, and by a data migration for the rows stored before it
(``tests/migrations/test_track_overviews.py``); the list keeps only the caller's own drawable tracks. Both are SQL
filtering questions.
"""

import uuid
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.crud as activity_streams_crud
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.activities.activity_streams.migration_service as activity_streams_migration
import modules.activities.activity_streams.models as activity_streams_models
import modules.activities.activity_streams.service as activity_streams_service
import modules.activities.activity_streams.track_overview as activity_streams_track_overview
from tests._factories.activities import make_activity_at, make_multisport, make_samples, make_stream
from tests._factories.users import make_user

_TYPE = activity_constants.ActivityType
_SAMPLES = activity_streams_models.ActivitySamples
_LATITUDE = [45.0, 45.01]
_LONGITUDE = [6.0, 6.01]
_ENCODED_TRACK = "_atqG_{rc@o}@o}@"


@pytest.fixture
def owner(db):
    return make_user(db)


def _at(day: str, time: str = "09:00") -> datetime:
    return datetime.fromisoformat(f"{day}T{time}:00+00:00")


def _activity(db: Session, user_id: uuid.UUID, day: str, time: str = "09:00", **overrides: object):
    """Stage a one-hour activity in Paris that starts on ``day`` at ``time`` UTC."""
    return make_activity_at(db, user_id, _at(day, time), timezone="Europe/Paris", **overrides)


def _track(
    db: Session,
    activity: activity_schema.ActivityRead,
    latitude: list[float | None] = _LATITUDE,
    longitude: list[float | None] = _LONGITUDE,
) -> None:
    make_samples(db, activity, [i * 1000 for i in range(len(latitude))], latitude=latitude, longitude=longitude)


def _heart_rate_only(db: Session, activity: activity_schema.ActivityRead) -> None:
    make_samples(db, activity, [0, 1000], heart_rate=[140.0, 141.0])


def _old_map_stream(db: Session, activity: activity_schema.ActivityRead) -> None:
    """Stage the map stream an activity stored before v0.22 has, one sample a second from its start."""
    make_stream(
        db,
        activity,
        activity_streams_constants.STREAM_TYPE_MAP,
        [
            {"time": f"{activity.start_time:%Y-%m-%dT%H:%M}:0{second}", "lat": lat, "lon": lon}
            for second, (lat, lon) in enumerate(zip(_LATITUDE, _LONGITUDE, strict=True))
        ],
    )


def _overview(db: Session, activity_id: uuid.UUID) -> str | None:
    db.expire_all()
    return db.scalar(select(_SAMPLES.track_overview).where(_SAMPLES.activity_id == activity_id))


def _tracked(db: Session, user_id: uuid.UUID, *days: str) -> list[uuid.UUID]:
    """Stage one activity with a drawable track per day, from 09:00 to 10:00, and return their ids in order."""
    ids = []
    for day in days:
        activity = _activity(db, user_id, day)
        _track(db, activity)
        ids.append(activity.id)
    return ids


def _walk(db: Session, user_id: uuid.UUID, *, num_records: int) -> list[list[uuid.UUID]]:
    """Read every slice of a user's tracks by following ``next_cursor``, as the global map does."""
    slices = []
    cursor = None
    while True:
        page = activity_streams_service.list_track_overviews(user_id, db, cursor=cursor, num_records=num_records)
        slices.append([item.activity_id for item in page.items])
        if page.next_cursor is None:
            return slices
        cursor = page.next_cursor


class TestOverviewIsStoredWithTheSamples:
    def test_samples_with_positions_store_their_overview(self, db, owner):
        activity = _activity(db, owner.id, "2026-07-01")

        _track(db, activity)

        assert _overview(db, activity.id) == _ENCODED_TRACK

    def test_samples_without_positions_store_the_empty_overview(self, db, owner):
        activity = _activity(db, owner.id, "2026-07-01")

        _heart_rate_only(db, activity)

        assert _overview(db, activity.id) == ""

    def test_old_streams_converted_to_samples_store_their_overview(self, db, owner):
        activity = _activity(db, owner.id, "2026-07-01")
        _old_map_stream(db, activity)

        activity_streams_integration.convert_legacy_streams(activity.id, db)

        assert _overview(db, activity.id) == _ENCODED_TRACK


class TestListTrackOverviews:
    def test_lists_only_the_callers_drawable_tracks_with_type_and_local_dates(self, db, owner):
        # 23:30 UTC on 31 December is already 1 January in Paris.
        run = _activity(db, owner.id, "2025-12-31", "23:30")
        _track(db, run)
        _heart_rate_only(db, _activity(db, owner.id, "2026-07-01"))
        _track(db, _activity(db, owner.id, "2026-07-02"), latitude=[45.0], longitude=[6.0])
        _track(db, _activity(db, owner.id, "2026-07-03", activity_type=_TYPE.VIRTUAL_RIDE.stored))
        # Stored before v0.22: it has a track once the reprocess converts its streams.
        _old_map_stream(db, _activity(db, owner.id, "2026-07-04"))
        _track(db, _activity(db, make_user(db).id, "2026-07-05"))

        page = activity_streams_service.list_track_overviews(owner.id, db, cursor=None, num_records=25)

        assert page.next_cursor is None
        assert [
            (item.activity_id, item.activity_type, item.started_at, item.ended_at, item.start_date, item.end_date)
            for item in page.items
        ] == [
            (
                run.id,
                _TYPE.RUN,
                datetime(2025, 12, 31, 23, 30, tzinfo=UTC),
                datetime(2026, 1, 1, 0, 30, tzinfo=UTC),
                date(2026, 1, 1),
                date(2026, 1, 1),
            )
        ]

    def test_an_activity_without_a_timezone_has_its_utc_dates(self, db, owner):
        indoor = make_activity_at(db, owner.id, _at("2025-12-31", "23:30"), timezone=None)
        _track(db, indoor)

        page = activity_streams_service.list_track_overviews(owner.id, db, cursor=None, num_records=25)

        assert [(item.start_date, item.end_date) for item in page.items] == [(date(2025, 12, 31), date(2026, 1, 1))]

    def test_an_activity_its_owner_hides_from_everyone_else_is_listed(self, db, owner):
        hidden = _activity(db, owner.id, "2026-07-01", is_hidden=True)
        _track(db, hidden)

        page = activity_streams_service.list_track_overviews(owner.id, db, cursor=None, num_records=25)

        assert [item.activity_id for item in page.items] == [hidden.id]

    def test_a_multisport_activity_is_drawn_by_its_legs_each_with_its_own_type(self, db, owner):
        parent, (swim, _, ride, _, run) = make_multisport(
            db, owner.id, start=_at("2026-07-01"), timezone="Europe/Paris"
        )
        for leg in (swim, ride, run):
            _track(db, leg)

        page = activity_streams_service.list_track_overviews(owner.id, db, cursor=None, num_records=25)

        assert [
            (item.activity_id, item.activity_type, item.track, [(leg.activity_type, leg.track) for leg in item.legs])
            for item in page.items
        ] == [
            (
                parent.id,
                _TYPE.MULTISPORT,
                None,
                [
                    (_TYPE.OPEN_WATER_SWIMMING, _ENCODED_TRACK),
                    (_TYPE.TRANSITION, None),
                    (_TYPE.RIDE, _ENCODED_TRACK),
                    (_TYPE.TRANSITION, None),
                    (_TYPE.RUN, _ENCODED_TRACK),
                ],
            )
        ]

    def test_a_multisport_activity_lists_its_legs_without_gps_so_each_counts_in_its_sport(self, db, owner):
        """A pool swim has no track, yet the summary counts it: the map needs its type to count it the same way."""
        parent, (swim, _, ride, _, run) = make_multisport(
            db, owner.id, start=_at("2026-07-01"), timezone="Europe/Paris"
        )
        _heart_rate_only(db, swim)
        for leg in (ride, run):
            _track(db, leg)

        page = activity_streams_service.list_track_overviews(owner.id, db, cursor=None, num_records=25)

        assert [(item.activity_id, [(leg.activity_type, leg.track) for leg in item.legs]) for item in page.items] == [
            (
                parent.id,
                [
                    (_TYPE.OPEN_WATER_SWIMMING, None),
                    (_TYPE.TRANSITION, None),
                    (_TYPE.RIDE, _ENCODED_TRACK),
                    (_TYPE.TRANSITION, None),
                    (_TYPE.RUN, _ENCODED_TRACK),
                ],
            )
        ]

    def test_a_multisport_activity_without_a_leg_to_draw_is_left_out(self, db, owner):
        _, legs = make_multisport(db, owner.id, start=_at("2026-07-01"), timezone="Europe/Paris")
        for leg in legs:
            _heart_rate_only(db, leg)

        page = activity_streams_service.list_track_overviews(owner.id, db, cursor=None, num_records=25)

        assert page.items == []

    def test_an_activity_other_than_multisport_has_its_own_track_and_no_legs(self, db, owner):
        (run,) = _tracked(db, owner.id, "2026-07-01")

        page = activity_streams_service.list_track_overviews(owner.id, db, cursor=None, num_records=25)

        assert [(item.activity_id, item.track, item.legs) for item in page.items] == [(run, _ENCODED_TRACK, [])]

    def test_a_multisport_activity_and_its_legs_take_one_place_in_a_slice(self, db, owner):
        (older,) = _tracked(db, owner.id, "2026-06-30")
        parent, legs = make_multisport(db, owner.id, start=_at("2026-07-01"), timezone="Europe/Paris")
        for leg in legs:
            _track(db, leg)

        assert _walk(db, owner.id, num_records=1) == [[parent.id], [older]]

    def test_walks_every_track_once_newest_first(self, db, owner):
        oldest, middle, newest = _tracked(db, owner.id, "2026-07-01", "2026-07-02", "2026-07-03")

        assert _walk(db, owner.id, num_records=2) == [[newest, middle], [oldest]]

    def test_activities_that_start_together_are_each_listed_once(self, db, owner):
        same_start = _tracked(db, owner.id, "2026-07-01", "2026-07-01", "2026-07-01")

        slices = _walk(db, owner.id, num_records=1)

        assert sorted(activity_id for page in slices for activity_id in page) == sorted(same_start)

    def test_a_slice_without_tracks_still_leads_to_the_next(self, db, owner):
        """A slice counts activities, so one of activities without GPS is empty and the walk goes on past it."""
        (newest,) = _tracked(db, owner.id, "2026-07-03")
        _heart_rate_only(db, _activity(db, owner.id, "2026-07-02"))
        (oldest,) = _tracked(db, owner.id, "2026-07-01")

        assert _walk(db, owner.id, num_records=1) == [[newest], [], [oldest]]

    def test_a_track_filled_in_during_a_walk_is_not_listed_twice(self, db, owner):
        """The data migration can fill a track between two slices; the cursor names a position, so nothing shifts."""
        (pending,) = _tracked(db, owner.id, "2026-07-03")
        db.execute(update(_SAMPLES).where(_SAMPLES.activity_id == pending).values(track_overview=None))
        middle, oldest = _tracked(db, owner.id, "2026-07-02", "2026-07-01")

        first = activity_streams_service.list_track_overviews(owner.id, db, cursor=None, num_records=2)
        activity_streams_migration.fill_track_overview(pending)
        second = activity_streams_service.list_track_overviews(owner.id, db, cursor=first.next_cursor, num_records=2)

        # Filled behind the cursor, the track shows on the next load of the map.
        assert [item.activity_id for item in first.items + second.items] == [middle, oldest]
        assert second.next_cursor is None

    def test_a_user_without_activities_gets_an_empty_slice(self, db, owner):
        page = activity_streams_service.list_track_overviews(owner.id, db, cursor=None, num_records=25)

        assert (page.items, page.next_cursor) == ([], None)


class TestFillTrackOverview:
    """The data migration fills one activity's overview at a time, each in a transaction of its own."""

    def test_samples_stored_again_while_their_overview_is_computed_keep_their_new_overview(
        self, committed_sessions, monkeypatch
    ):
        """A reprocess can store an activity's samples again between the migration's read and its write."""
        with committed_sessions() as db:
            activity = _activity(db, make_user(db).id, "2026-07-01")
            _track(db, activity)
            db.execute(update(_SAMPLES).values(track_overview=None))
            db.commit()
        compute = activity_streams_track_overview.overview_of

        def store_again_then_compute(latitude, longitude):
            # Storing the samples again computes their own overview with the real function.
            monkeypatch.setattr(activity_streams_track_overview, "overview_of", compute)
            with committed_sessions() as other:
                activity_streams_crud.delete_activity_samples(activity.id, other)
                _track(other, activity, latitude=[46.0, 46.01], longitude=[7.0, 7.01])
                other.commit()
            return compute(latitude, longitude)

        monkeypatch.setattr(activity_streams_track_overview, "overview_of", store_again_then_compute)

        assert activity_streams_migration.fill_track_overview(activity.id) is False

        with committed_sessions() as db:
            stored_again = _overview(db, activity.id)
        assert stored_again not in (None, "", _ENCODED_TRACK)

    def test_samples_that_already_have_an_overview_are_left_alone(self, db):
        activity = _activity(db, make_user(db).id, "2026-07-01")
        _track(db, activity)
        db.commit()

        assert activity_streams_migration.fill_track_overview(activity.id) is False
        assert _overview(db, activity.id) == _ENCODED_TRACK

    def test_samples_deleted_meanwhile_leave_nothing_to_fill(self, db):
        activity = _activity(db, make_user(db).id, "2026-07-01")
        db.commit()

        assert activity_streams_migration.fill_track_overview(activity.id) is False
