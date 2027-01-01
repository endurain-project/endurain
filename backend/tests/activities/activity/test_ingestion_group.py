"""Storing a multisport group: the parent and its legs in one transaction, their sources, privacy and events."""

import threading
from datetime import timedelta

import pytest
from sqlalchemy import func, select

import modules.activities.activity.audit_actions as activity_audit_actions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.events as activity_events
import modules.activities.activity.ingestion_service as ingestion_service
import modules.activities.activity.models as activity_models
import modules.activities.activity_laps.models as laps_models
import modules.activities.activity_social.models as social_models
import modules.activities.computation as computation
from tests._factories.activities import (
    DEFAULT_START,
    make_activity_at,
    make_comment,
    make_like,
    make_parsed_activity,
)
from tests._factories.users import audit_rows_of, make_user

_Type = activity_constants.ActivityType
_Visibility = activity_constants.ActivityVisibility
_LEG_TYPES = (_Type.RUN, _Type.RIDE, _Type.RUN)
_LAP = {"start_time": DEFAULT_START, "total_distance": 1000.0}


def _group(user_id, *, hash_="abc", parent_fields=None, leg_fields=None):
    """The parsed parent and legs of a file of three 20-minute legs, as the pipeline hands them over."""
    source = activity_contracts.ImportSource(channel="upload", content_hash=hash_)
    legs = [
        make_parsed_activity(
            user_id,
            source=source,
            start=DEFAULT_START + timedelta(minutes=20 * index),
            end_time=DEFAULT_START + timedelta(minutes=20 * (index + 1)),
            activity_type=leg_type.stored,
            name=leg_type.label,
            components={"laps": [_LAP]},
            **(leg_fields or {}),
        )
        for index, leg_type in enumerate(_LEG_TYPES)
    ]
    parent = make_parsed_activity(
        user_id,
        source=source,
        end_time=DEFAULT_START + timedelta(hours=1),
        activity_type=_Type.MULTISPORT.stored,
        name="Triathlon",
        components={"samples": None, "laps": []},
        **(parent_fields or {}),
    )
    return parent, legs


def _rows(db):
    return list(db.scalars(select(activity_models.Activity).order_by(activity_models.Activity.start_time)))


def _sources(db, **filters):
    return list(
        db.scalars(
            select(activity_models.ActivitySource)
            .where(*(getattr(activity_models.ActivitySource, name) == value for name, value in filters.items()))
            .order_by(activity_models.ActivitySource.session_start)
        )
    )


def _whole_and_sessions(db):
    """The source of the whole file, and the sources of its sessions in start order."""
    sources = _sources(db)
    [whole] = [source for source in sources if source.session_start is None]
    return whole, [source for source in sources if source.session_start is not None]


def _group_rows(db):
    parents = {source.activity_id for source in _sources(db, file_sha256="abc")}
    return [row for row in _rows(db) if row.id in parents or row.parent_activity_id in parents]


@pytest.fixture
def owner(db):
    return make_user(db, timezone="UTC")


class TestStoringAGroup:
    def test_the_parent_and_its_legs_are_stored_and_the_parent_is_returned(self, db, owner):
        parent, legs = _group(owner.id)

        stored = ingestion_service.ingest_group(parent, legs, db).activities

        [top] = stored
        rows = {row.id: row for row in _rows(db)}
        assert len(rows) == 4
        assert rows[top.id].activity_type == _Type.MULTISPORT.stored
        assert rows[top.id].parent_activity_id is None
        leg_rows = [row for row in rows.values() if row.id != top.id]
        assert {row.parent_activity_id for row in leg_rows} == {top.id}
        assert db.scalar(select(func.count()).select_from(laps_models.ActivityLaps)) == 3

    def test_the_parent_and_every_leg_are_stamped_with_the_current_analysis_version(self, db, owner):
        parent, legs = _group(owner.id)

        ingestion_service.ingest_group(parent, legs, db)
        assert {row.analysis_version for row in _rows(db)} == {computation.ANALYSIS_VERSION}

    def test_a_session_closed_without_committing_leaves_nothing(self, committed_sessions, arrange):
        user = arrange(lambda db: make_user(db, timezone="UTC"))
        with committed_sessions() as db:
            parent, legs = _group(user.id)
            ingestion_service.ingest_group(parent, legs, db)
        with committed_sessions() as db:
            assert _rows(db) == []

    def test_the_parent_holds_the_whole_files_source_and_each_leg_its_sessions(self, db, owner):
        parent, legs = _group(owner.id)

        [top] = ingestion_service.ingest_group(parent, legs, db).activities

        whole, sessions = _whole_and_sessions(db)
        assert whole.session_start is None
        assert (whole.activity_id, whole.kind, whole.file_sha256) == (top.id, "file", "abc")
        assert [source.session_start for source in sessions] == [
            DEFAULT_START + timedelta(minutes=20 * index) for index in range(3)
        ]
        assert {source.activity_id for source in sessions}.isdisjoint({top.id})

    def test_a_garmin_group_holds_the_bare_garmin_id_on_the_parent_and_the_id_with_the_start_on_each_leg(
        self, db, owner
    ):
        parent, legs = _group(owner.id, hash_=None, parent_fields={"garminconnect_activity_id": 77})
        for leg in legs:
            leg.activity.garminconnect_activity_id = 77

        [top] = ingestion_service.ingest_group(parent, legs, db).activities

        whole, sessions = _whole_and_sessions(db)
        assert (whole.activity_id, whole.kind, whole.external_id, whole.session_start) == (top.id, "garmin", "77", None)
        assert len(sessions) == 3
        assert {source.external_id for source in sessions} == {"77"}
        assert top.garminconnect_activity_id == 77

    def test_the_legs_take_the_privacy_of_the_parent(self, db, owner):
        parent, legs = _group(owner.id, parent_fields={"visibility": 2, "hide_hr": True, "hide_map": True})

        ingestion_service.ingest_group(parent, legs, db)
        for row in _rows(db):
            assert (row.visibility, row.hide_hr, row.hide_map, row.hide_power) == (2, True, True, False)

    def test_the_callers_leg_objects_are_left_as_they_were(self, db, owner):
        parent, legs = _group(owner.id, parent_fields={"hide_hr": True})

        ingestion_service.ingest_group(parent, legs, db)
        assert [leg.activity.hide_hr for leg in legs] == [False, False, False]


class TestAnActivityElsewhereInTime:
    def test_a_group_is_stored_whole_and_visible_beside_an_activity_a_day_away(self, db, owner):
        make_activity_at(db, owner.id, DEFAULT_START + timedelta(days=1), name="elsewhere")
        parent, legs = _group(owner.id)

        ingestion_service.ingest_group(parent, legs, db)
        assert [row.is_hidden for row in _group_rows(db)] == [False] * 4


class TestEvents:
    def test_created_is_published_for_the_parent_and_each_leg_with_the_parent_named_on_the_legs(
        self, db, owner, published
    ):
        parent, legs = _group(owner.id)

        [top] = ingestion_service.ingest_group(parent, legs, db).activities
        db.commit()

        events = published[activity_events.ACTIVITY_CREATED]
        assert len(events) == 4
        by_parent = [event.payload["parent_activity_id"] for event in events]
        assert by_parent.count(None) == 1
        assert by_parent.count(str(top.id)) == 3
        assert next(e for e in events if e.payload["parent_activity_id"] is None).payload["activity_id"] == str(top.id)
        assert {event.source for event in events} == {"ingest:upload"}

    def test_a_stand_alone_activity_is_published_without_a_parent(self, db, owner, published):
        ingestion_service.store_parsed_activity(make_parsed_activity(owner.id), db)
        db.commit()

        [event] = published[activity_events.ACTIVITY_CREATED]
        assert event.payload["parent_activity_id"] is None

    def test_no_event_carries_a_duplicate_flag(self, db, owner, published):
        parent, legs = _group(owner.id)

        ingestion_service.ingest_group(parent, legs, db)
        db.commit()

        assert all("duplicate_start_time" not in event.payload for event in published[activity_events.ACTIVITY_CREATED])


class TestReimport:
    def test_a_second_import_returns_the_stored_parent_and_stages_nothing(self, db, owner, published):
        parent, legs = _group(owner.id)
        [first] = ingestion_service.ingest_group(parent, legs, db).activities
        db.commit()

        again_parent, again_legs = _group(owner.id)
        [second] = ingestion_service.ingest_group(again_parent, again_legs, db).activities
        db.commit()

        assert second.id == first.id
        assert len(_rows(db)) == 4
        assert len(published[activity_events.ACTIVITY_CREATED]) == 4

    def test_a_file_stored_leg_by_leg_before_grouping_existed_returns_those_legs_and_stores_nothing(
        self, db, owner, published
    ):
        _parent, legs = _group(owner.id)
        old = [ingestion_service.store_parsed_activity(leg, db) for leg in legs]
        db.commit()
        parent, legs = _group(owner.id)

        stored = ingestion_service.ingest_group(parent, legs, db).activities
        db.commit()

        assert [activity.id for activity in stored] == [activity.id for activity in old]
        assert len(_rows(db)) == 3
        assert all(row.parent_activity_id is None for row in _rows(db))
        assert len(published[activity_events.ACTIVITY_CREATED]) == 3

    def test_one_leg_stored_before_grouping_is_enough_to_keep_the_file_ungrouped(self, db, owner):
        _parent, legs = _group(owner.id)
        old = ingestion_service.store_parsed_activity(legs[1], db)
        parent, legs = _group(owner.id)

        stored = ingestion_service.ingest_group(parent, legs, db).activities

        assert [activity.id for activity in stored] == [old.id]
        assert len(_rows(db)) == 1


class TestALoserOfTheRace:
    def test_that_finds_the_winners_legs_returns_the_winners_parent_not_its_legs(self, db, owner, monkeypatch):
        parent, legs = _group(owner.id)
        [winner] = ingestion_service.ingest_group(parent, legs, db).activities
        db.commit()
        # The other import looked for the parent before the winner committed, and for the legs after.
        lookup = ingestion_service.activity_source_crud.get_activity_id_by_source
        missed: list[object] = []

        def parent_not_yet_committed(user_id, source, session):
            if source.session_start is None and not missed:
                missed.append(source)
                return None
            return lookup(user_id, source, session)

        monkeypatch.setattr(
            ingestion_service.activity_source_crud, "get_activity_id_by_source", parent_not_yet_committed
        )
        parent, legs = _group(owner.id)

        stored = ingestion_service.ingest_group(parent, legs, db).activities

        assert [activity.id for activity in stored] == [winner.id]
        assert len(_group_rows(db)) == 4


class TestRace:
    def test_concurrent_imports_of_one_group_store_it_once_and_every_loser_returns_the_winner(
        self, committed_sessions, arrange
    ):
        user = arrange(lambda db: make_user(db, timezone="UTC"))
        barrier = threading.Barrier(4)
        results: list[object] = []
        errors: list[BaseException] = []

        def import_it():
            try:
                barrier.wait()
                with committed_sessions() as db:
                    parent, legs = _group(user.id)
                    [top] = ingestion_service.ingest_group(parent, legs, db).activities
                    db.commit()
                    results.append(top.id)
            except BaseException as err:
                errors.append(err)

        threads = [threading.Thread(target=import_it) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert errors == []
        assert len(set(results)) == 1
        with committed_sessions() as db:
            assert len(_rows(db)) == 4


def _stored_leg(db, owner_id, index, leg_type, **fields):
    """A stand-alone activity of the effort of leg ``index`` of :func:`_group`, stored before the file."""
    return make_activity_at(
        db,
        owner_id,
        DEFAULT_START + timedelta(minutes=20 * index),
        duration=timedelta(minutes=20),
        activity_type=leg_type.stored,
        **fields,
    )


class TestAGroupOverActivitiesStoredOnTheirOwn:
    def test_the_stored_activity_of_a_legs_effort_becomes_that_leg_and_the_rest_of_the_group_is_created(
        self, db, owner
    ):
        ride = _stored_leg(db, owner.id, 1, _Type.RIDE, name="Lunch ride", strava_activity_id=5)
        db.commit()
        parent, legs = _group(owner.id)

        result = ingestion_service.ingest_group(parent, legs, db, allow_recompute=True)
        db.commit()

        assert result.outcome is activity_contracts.IngestOutcome.REGROUPED
        [top] = result.activities
        assert top.activity_type is _Type.MULTISPORT
        leg_rows = [row for row in _rows(db) if row.parent_activity_id == top.id]
        assert [row.activity_type for row in leg_rows] == [leg_type.stored for leg_type in _LEG_TYPES]
        assert leg_rows[1].id == ride.id
        assert (leg_rows[1].name, leg_rows[1].version) == ("Lunch ride", 2)
        assert len(_rows(db)) == 4
        assert [(source.kind, source.session_start) for source in _sources(db, activity_id=top.id)] == [("file", None)]

    def test_a_leg_that_is_a_better_record_than_the_stored_activity_is_handed_back_for_its_recompute(self, db, owner):
        ride = _stored_leg(db, owner.id, 1, _Type.RIDE, strava_activity_id=5)
        parent, legs = _group(owner.id)

        result = ingestion_service.ingest_group(parent, legs, db, allow_recompute=True)

        [better] = result.better_legs
        assert better.parsed is legs[1]
        assert (better.result.outcome, better.result.activity.id) == (
            activity_contracts.IngestOutcome.BETTER_SOURCE,
            ride.id,
        )
        assert (better.result.source.file_sha256, better.result.source.session_start) == (
            "abc",
            legs[1].activity.start_time,
        )
        assert [source.kind for source in _sources(db, activity_id=ride.id)] == ["strava"], "the recompute adds it"

    def test_a_stored_activity_whose_record_is_as_good_keeps_its_values_and_takes_the_legs_source(self, db, owner):
        ride = _stored_leg(db, owner.id, 1, _Type.RIDE, name="Mine", distance=1234)
        parent, legs = _group(owner.id)

        result = ingestion_service.ingest_group(parent, legs, db, allow_recompute=True)

        assert result.better_legs == ()
        row = db.get(activity_models.Activity, ride.id)
        assert (row.name, row.distance, row.parent_activity_id) == ("Mine", 1234, result.activity.id)
        assert sorted((source.kind, source.file_sha256) for source in _sources(db, activity_id=ride.id)) == [
            ("file", "abc"),
            ("unknown", None),
        ]

    def test_the_group_takes_the_strictest_privacy_of_the_stored_activities_and_the_owners_defaults(self, db, owner):
        _stored_leg(db, owner.id, 1, _Type.RIDE, visibility=_Visibility.FOLLOWERS, hide_map=True)
        parent, legs = _group(owner.id, parent_fields={"visibility": 0, "hide_hr": True})

        ingestion_service.ingest_group(parent, legs, db, allow_recompute=True)

        for row in _rows(db):
            assert (row.visibility, row.hide_map, row.hide_hr, row.hide_power) == (1, True, True, False)

    def test_the_adopted_activity_whose_visibility_changed_gets_an_audit_row(self, db, owner):
        ride = _stored_leg(db, owner.id, 1, _Type.RIDE, visibility=_Visibility.FOLLOWERS)
        parent, legs = _group(owner.id, parent_fields={"visibility": 0, "hide_hr": True})

        ingestion_service.ingest_group(parent, legs, db, allow_recompute=True)

        [row] = audit_rows_of(db, activity_audit_actions.VISIBILITY_UPDATE.id)
        assert (row.target_id, row.details["changed_fields"]) == (str(ride.id), ["hide_hr"])

    def test_created_is_published_for_the_parent_and_the_new_legs_and_updated_for_the_adopted_one(
        self, db, owner, published
    ):
        ride = _stored_leg(db, owner.id, 1, _Type.RIDE, is_race=True)
        db.commit()
        published[activity_events.ACTIVITY_CREATED].clear()
        parent, legs = _group(owner.id)

        [top] = ingestion_service.ingest_group(parent, legs, db, allow_recompute=True).activities
        db.commit()

        created = [event.payload for event in published[activity_events.ACTIVITY_CREATED]]
        assert sorted(str(payload["parent_activity_id"]) for payload in created) == sorted(
            ["None", str(top.id), str(top.id)]
        )
        assert str(ride.id) not in {payload["activity_id"] for payload in created}
        [updated] = published[activity_events.ACTIVITY_UPDATED]
        assert updated.payload["activity_id"] == str(ride.id)
        assert {"is_race", "parent_activity_id"} <= set(updated.payload["changed_fields"])
        assert db.get(activity_models.Activity, ride.id).is_race is None

    @pytest.mark.parametrize(
        ("answers", "changed"),
        [([True], [0]), ([False], [0]), ([None], []), ([None, True, None], [1]), ([True, None, False], [0, 2])],
    )
    def test_race_changed_is_published_for_each_adopted_activity_that_loses_its_answer_and_no_other(
        self, db, owner, published, answers, changed
    ):
        stored = [
            _stored_leg(db, owner.id, index, _LEG_TYPES[index], is_race=answer) for index, answer in enumerate(answers)
        ]
        db.commit()
        parent, legs = _group(owner.id)

        [top] = ingestion_service.ingest_group(parent, legs, db, allow_recompute=True).activities
        db.commit()

        assert {db.get(activity_models.Activity, leg.id).parent_activity_id for leg in stored} == {top.id}
        assert sorted(
            (event.payload["activity_id"], event.payload["user_id"], event.source)
            for event in published[activity_events.ACTIVITY_RACE_CHANGED]
        ) == sorted((str(stored[index].id), str(owner.id), "ingest:upload") for index in changed)

    def test_the_updated_event_of_an_adopted_activity_names_the_ingest_as_its_source(self, db, owner, published):
        _stored_leg(db, owner.id, 1, _Type.RIDE)
        db.commit()
        parent, legs = _group(owner.id)

        ingestion_service.ingest_group(parent, legs, db, allow_recompute=True)
        db.commit()

        assert {event.source for event in published[activity_events.ACTIVITY_UPDATED]} == {"ingest:upload"}

    def test_stored_activities_of_several_legs_all_become_their_legs(self, db, owner):
        first = _stored_leg(db, owner.id, 0, _Type.RUN)
        last = _stored_leg(db, owner.id, 2, _Type.TRAIL_RUN)
        parent, legs = _group(owner.id)

        [top] = ingestion_service.ingest_group(parent, legs, db, allow_recompute=True).activities

        leg_rows = [row for row in _rows(db) if row.parent_activity_id == top.id]
        assert [row.id for row in leg_rows][::2] == [first.id, last.id]
        assert leg_rows[1].activity_type == _Type.RIDE.stored
        assert len(_rows(db)) == 4

    def test_the_likes_and_comments_of_the_stored_activities_move_to_the_group_one_like_per_person(self, db, owner):
        first = _stored_leg(db, owner.id, 0, _Type.RUN)
        last = _stored_leg(db, owner.id, 2, _Type.RUN)
        friend = make_user(db)
        earliest = make_like(db, first, friend.id, created_at=DEFAULT_START + timedelta(hours=2))
        make_like(db, last, friend.id, created_at=DEFAULT_START + timedelta(hours=3))
        comments = [make_comment(db, first, friend.id).id, make_comment(db, last, friend.id).id]
        parent, legs = _group(owner.id)

        [top] = ingestion_service.ingest_group(parent, legs, db, allow_recompute=True).activities

        db.expire_all()
        likes = db.scalars(select(social_models.ActivityLike)).all()
        assert [(like.id, like.activity_id) for like in likes] == [(earliest.id, top.id)]
        moved = db.scalars(select(social_models.ActivityComment)).all()
        assert sorted((comment.id, comment.activity_id) for comment in moved) == sorted(
            (comment_id, top.id) for comment_id in comments
        )

    def test_a_visible_activity_of_a_legs_effort_is_adopted_before_a_hidden_duplicate(self, db, owner):
        hidden = _stored_leg(db, owner.id, 1, _Type.RIDE, is_hidden=True)
        visible = make_activity_at(
            db,
            owner.id,
            DEFAULT_START + timedelta(minutes=22),
            duration=timedelta(minutes=18),
            activity_type=_Type.RIDE.stored,
        )
        parent, legs = _group(owner.id)

        [top] = ingestion_service.ingest_group(parent, legs, db, allow_recompute=True).activities

        assert db.get(activity_models.Activity, visible.id).parent_activity_id == top.id
        assert db.get(activity_models.Activity, hidden.id).parent_activity_id is None

    def test_a_stored_activity_of_the_groups_time_but_no_legs_effort_leaves_the_group_on_its_own(self, db, owner):
        yoga = make_activity_at(
            db, owner.id, DEFAULT_START, duration=timedelta(hours=1), activity_type=_Type.YOGA.stored
        )
        parent, legs = _group(owner.id)

        result = ingestion_service.ingest_group(parent, legs, db, allow_recompute=True)

        assert result.outcome is activity_contracts.IngestOutcome.CREATED
        assert result.activity.id != yoga.id
        assert db.get(activity_models.Activity, yoga.id).parent_activity_id is None
        assert len(_rows(db)) == 5

    def test_a_second_import_of_the_file_returns_the_regrouped_parent(self, db, owner):
        _stored_leg(db, owner.id, 1, _Type.RIDE)
        parent, legs = _group(owner.id)
        [top] = ingestion_service.ingest_group(parent, legs, db, allow_recompute=True).activities
        db.commit()
        parent, legs = _group(owner.id)

        again = ingestion_service.ingest_group(parent, legs, db, allow_recompute=True)

        assert (again.outcome, again.activity.id) == (activity_contracts.IngestOutcome.EXISTING, top.id)
