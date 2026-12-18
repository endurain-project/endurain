"""Storing a parsed activity: its children, its sources, the duplicate-start flag and what a failure leaves."""

import uuid
from datetime import timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.events as activity_events
import modules.activities.activity.ingestion_service as ingestion_service
import modules.activities.activity.models as activity_models
import modules.activities.activity_laps.models as laps_models
import modules.activities.computation as computation
from tests._factories.activities import (
    DEFAULT_START,
    make_activity_at,
    make_parsed_activity,
    set_activity_created_at,
)
from tests._factories.gears import make_gear
from tests._factories.users import make_user

_LAP = {"start_time": DEFAULT_START, "total_distance": 1000.0}


def _count(db, model) -> int:
    return db.scalar(select(func.count()).select_from(model)) or 0


@pytest.fixture
def user(arrange):
    return arrange(lambda db: make_user(db, timezone="UTC"))


class TestStoring:
    def test_the_activity_and_its_components_are_stored_in_the_callers_transaction(self, db, published):
        owner = make_user(db)

        stored = ingestion_service.store_parsed_activity(
            make_parsed_activity(owner.id, components={"laps": [_LAP, _LAP], "sets": None}), db
        )

        row = db.get(activity_models.Activity, stored.id)
        assert (row.name, row.user_id) == ("Imported ride", owner.id)
        assert _count(db, laps_models.ActivityLaps) == 2
        assert published[activity_events.ACTIVITY_CREATED] == []

    def test_created_is_published_after_the_commit_with_the_source_and_the_owner(self, db, published):
        owner = make_user(db)

        stored = ingestion_service.store_parsed_activity(
            make_parsed_activity(owner.id, source=activity_contracts.ImportSource(channel="upload")), db
        )
        db.commit()

        [event] = published[activity_events.ACTIVITY_CREATED]
        assert event.payload["activity_id"] == str(stored.id)
        assert event.payload["user_id"] == str(owner.id)
        assert "duplicate_start_time" not in event.payload
        assert event.source == "ingest:upload"

    def test_an_activity_with_no_source_is_published_from_an_unknown_source(self, db, published):
        owner = make_user(db)

        ingestion_service.store_parsed_activity(make_parsed_activity(owner.id), db)
        db.commit()

        assert [e.source for e in published[activity_events.ACTIVITY_CREATED]] == ["ingest:unknown"]

    def test_an_activity_of_another_sport_at_the_same_start_is_stored_visible_and_published_as_new(self, db, published):
        owner = make_user(db)
        first = ingestion_service.store_parsed_activity(make_parsed_activity(owner.id), db)

        other = ingestion_service.store_parsed_activity(
            make_parsed_activity(
                owner.id, name="Swim", activity_type=activity_constants.ActivityType.LAP_SWIMMING.stored
            ),
            db,
        )
        db.commit()

        assert other.id != first.id
        assert (first.is_hidden, other.is_hidden) == (False, False)
        assert len(published[activity_events.ACTIVITY_CREATED]) == 2


class TestFailures:
    def test_an_unknown_component_fails_closed_before_anything_is_stored(self, user, committed_sessions, published):
        with committed_sessions() as db:
            with pytest.raises(core_exceptions.ProcessingError):
                ingestion_service.store_parsed_activity(
                    make_parsed_activity(user.id, components={"telemetry": [1]}), db
                )
            db.commit()

        with committed_sessions() as db:
            assert _count(db, activity_models.Activity) == 0
        assert published[activity_events.ACTIVITY_CREATED] == []

    def test_an_unknown_component_is_refused_even_when_the_activity_is_already_stored(self, user, committed_sessions):
        source = activity_contracts.ImportSource(channel="upload", content_hash="k")
        with committed_sessions() as db:
            ingestion_service.store_parsed_activity(make_parsed_activity(user.id, source=source), db)
            db.commit()

        with committed_sessions() as db, pytest.raises(core_exceptions.ProcessingError):
            ingestion_service.store_parsed_activity(
                make_parsed_activity(user.id, source=source, components={"telemetry": [1]}), db
            )

    def test_rows_of_the_wrong_shape_for_a_component_propagate_and_leave_nothing_once_the_session_closes(
        self, user, committed_sessions, published
    ):
        with committed_sessions() as db, pytest.raises(ValidationError):
            ingestion_service.store_parsed_activity(make_parsed_activity(user.id, components={"laps": "not rows"}), db)

        with committed_sessions() as db:
            assert _count(db, activity_models.Activity) == 0
        assert published[activity_events.ACTIVITY_CREATED] == []

    def test_a_session_closed_without_committing_leaves_nothing_and_publishes_nothing(
        self, user, committed_sessions, published
    ):
        with committed_sessions() as db:
            ingestion_service.store_parsed_activity(make_parsed_activity(user.id, components={"laps": [_LAP]}), db)

        with committed_sessions() as db:
            assert (_count(db, activity_models.Activity), _count(db, laps_models.ActivityLaps)) == (0, 0)
        assert published[activity_events.ACTIVITY_CREATED] == []


class TestReimport:
    def test_a_file_hash_makes_a_second_import_a_no_op_that_returns_the_first(
        self, user, committed_sessions, published
    ):
        source = activity_contracts.ImportSource(channel="upload", content_hash="same-key")
        with committed_sessions() as db:
            first = ingestion_service.store_parsed_activity(make_parsed_activity(user.id, source=source), db)
            db.commit()
        with committed_sessions() as db:
            second = ingestion_service.store_parsed_activity(
                make_parsed_activity(user.id, source=source, components={"laps": [_LAP]}), db
            )
            db.commit()

        assert second.id == first.id
        with committed_sessions() as db:
            assert (_count(db, activity_models.Activity), _count(db, laps_models.ActivityLaps)) == (1, 0)
        assert len(published[activity_events.ACTIVITY_CREATED]) == 1

    def test_the_same_key_of_another_user_is_a_different_activity(self, user, arrange, committed_sessions):
        other = arrange(lambda db: make_user(db))
        source = activity_contracts.ImportSource(channel="upload", content_hash="same-key")
        with committed_sessions() as db:
            first = ingestion_service.store_parsed_activity(make_parsed_activity(user.id, source=source), db)
            second = ingestion_service.store_parsed_activity(make_parsed_activity(other.id, source=source), db)
            db.commit()

        assert first.id != second.id

    @pytest.mark.parametrize(
        ("fields", "source", "expected"),
        [
            (
                {"strava_activity_id": 7, "garminconnect_activity_id": 8},
                None,
                ("strava", "7", None, None, 0, "strava_sync"),
            ),
            (
                {"garminconnect_activity_id": 8},
                None,
                ("garmin", "8", None, DEFAULT_START.replace(microsecond=0), 2, "garmin_sync"),
            ),
            (
                {},
                activity_contracts.ImportSource(channel="upload", content_hash="abc", precedence=1),
                ("file", None, "abc", DEFAULT_START.replace(microsecond=0), 1, "upload"),
            ),
            (
                {"strava_activity_id": 7},
                activity_contracts.ImportSource(channel="upload", content_hash="abc"),
                ("strava", "7", None, None, 0, "upload"),
            ),
            (
                {},
                activity_contracts.ImportSource(channel="bulk_import", content_hash="abc"),
                ("file", None, "abc", DEFAULT_START.replace(microsecond=0), 2, "bulk_import"),
            ),
            (
                {"strava_activity_id": 7},
                activity_contracts.ImportSource(channel="strava_sync", precedence=0),
                ("strava", "7", None, None, 0, "strava_sync"),
            ),
            (
                {"garminconnect_activity_id": 8},
                activity_contracts.ImportSource(channel="garmin_sync"),
                ("garmin", "8", None, DEFAULT_START.replace(microsecond=0), 2, "garmin_sync"),
            ),
            (
                {"garminconnect_activity_id": 8},
                activity_contracts.ImportSource(channel="reprocess"),
                ("garmin", "8", None, DEFAULT_START.replace(microsecond=0), 2, "garmin_sync"),
            ),
            ({}, activity_contracts.ImportSource(channel="upload"), ("unknown", None, None, None, 2, "upload")),
            (
                {},
                activity_contracts.ImportSource(channel="bulk_import"),
                ("unknown", None, None, None, 2, "bulk_import"),
            ),
            ({}, activity_contracts.ImportSource(channel="reprocess"), ("unknown", None, None, None, 2, None)),
            ({}, None, ("unknown", None, None, None, 2, None)),
        ],
    )
    def test_the_stored_source_is_the_provider_id_then_the_file_hash_with_the_start(self, db, fields, source, expected):
        owner = make_user(db)

        stored = ingestion_service.store_parsed_activity(make_parsed_activity(owner.id, source=source, **fields), db)

        rows = db.scalars(
            select(activity_models.ActivitySource).where(activity_models.ActivitySource.activity_id == stored.id)
        ).all()
        found = [(r.kind, r.external_id, r.file_sha256, r.session_start, r.precedence, r.channel) for r in rows]
        assert found == [expected]

    def test_the_same_provider_id_stored_twice_is_a_no_op(self, db):
        owner = make_user(db)
        strava = activity_contracts.ImportSource(channel="strava_sync", precedence=0)
        garmin = activity_contracts.ImportSource(channel="garmin_sync")

        def store():
            return [
                ingestion_service.store_parsed_activity(
                    make_parsed_activity(owner.id, source=strava, strava_activity_id=5_000_000_000_000), db
                ),
                ingestion_service.store_parsed_activity(
                    make_parsed_activity(owner.id, source=garmin, garminconnect_activity_id=9), db
                ),
            ]

        first = store()
        again = store()

        assert [a.id for a in again] == [a.id for a in first]
        assert first[0].strava_activity_id == 5_000_000_000_000
        assert first[1].garminconnect_activity_id == 9
        assert _count(db, activity_models.ActivitySource) == 2

    def test_activities_of_one_garmin_file_stay_distinct_by_their_start(self, db):
        owner = make_user(db)
        first = ingestion_service.store_parsed_activity(make_parsed_activity(owner.id, garminconnect_activity_id=8), db)
        second = ingestion_service.store_parsed_activity(
            make_parsed_activity(owner.id, garminconnect_activity_id=8, start=DEFAULT_START + timedelta(hours=3)), db
        )
        again = ingestion_service.store_parsed_activity(make_parsed_activity(owner.id, garminconnect_activity_id=8), db)

        assert first.id != second.id
        assert again.id == first.id


class TestIntegrityFailures:
    """A constraint the dedup race does not explain is a processing failure, not a duplicate."""

    def test_an_owner_who_does_not_exist_with_no_source_is_a_processing_failure(self, committed_sessions):
        with committed_sessions() as db, pytest.raises(core_exceptions.ProcessingError):
            ingestion_service.store_parsed_activity(make_parsed_activity(uuid.uuid4()), db)

    def test_an_owner_who_does_not_exist_with_a_source_nobody_stored_is_a_processing_failure(self, committed_sessions):
        source = activity_contracts.ImportSource(channel="upload", content_hash="orphan")

        with committed_sessions() as db, pytest.raises(core_exceptions.ProcessingError):
            ingestion_service.store_parsed_activity(make_parsed_activity(uuid.uuid4(), source=source), db)

    def test_nothing_is_stored_by_a_failed_import(self, committed_sessions):
        with committed_sessions() as db, pytest.raises(core_exceptions.ProcessingError):
            ingestion_service.store_parsed_activity(make_parsed_activity(uuid.uuid4()), db)

        with committed_sessions() as db:
            assert _count(db, activity_models.Activity) == 0

    def test_a_garmin_activity_without_a_start_is_identified_by_its_id_alone(self):
        activity = activity_contracts.ActivityCore.model_construct(
            start_time=None, garminconnect_activity_id=8, strava_activity_id=None
        )

        source = ingestion_service._identity(activity_contracts.ParsedActivity(activity=activity, components={}))

        assert source is not None
        assert (source.kind, source.external_id, source.session_start) == ("garmin", "8", None)


class TestAnalysisVersionStamp:
    @pytest.mark.parametrize(
        "source",
        [
            activity_contracts.ImportSource(channel="upload", content_hash="abc"),
            activity_contracts.ImportSource(channel="bulk_import", content_hash="abd"),
            activity_contracts.ImportSource(channel="garmin_sync"),
            activity_contracts.ImportSource(channel="strava_sync"),
        ],
        ids=lambda source: source.channel,
    )
    def test_an_ingested_activity_is_stamped_with_the_current_analysis_version(self, db, source):
        owner = make_user(db)

        stored = ingestion_service.store_parsed_activity(make_parsed_activity(owner.id, source=source), db)

        assert db.get(activity_models.Activity, stored.id).analysis_version == computation.ANALYSIS_VERSION
        assert computation.ANALYSIS_VERSION >= 1


class TestMergeOfALiveStravaCopy:
    """A live Strava copy merged into an activity of another origin, which others may see: Strava's text stays out."""

    _GARMIN = activity_contracts.NewSource(
        "garmin", "25303695872", None, DEFAULT_START, activity_constants.SOURCE_PRECEDENCE_DEVICE_FILE, "garmin_sync"
    )

    @staticmethod
    def _strava(external_id: str) -> activity_contracts.NewSource:
        return activity_contracts.NewSource(
            "strava", external_id, None, None, activity_constants.SOURCE_PRECEDENCE_API, "strava_sync"
        )

    def _merge_pair(self, db, owner, *, kept_source=None, kept_description=None, **strava_fields):
        kept = make_activity_at(
            db, owner.id, DEFAULT_START, source=kept_source or self._GARMIN, description=kept_description
        )
        # Stored first, so it is the kept one of two copies whose sources rank the same.
        set_activity_created_at(db, kept.id, DEFAULT_START - timedelta(days=1))
        make_activity_at(db, owner.id, DEFAULT_START, source=self._strava("9"), **strava_fields)
        [plan] = ingestion_service.plan_merges(owner.id, db)
        assert plan.kept_id == kept.id
        merged = ingestion_service.merge(plan, owner.id, db, source="test")
        db.expire_all()
        return plan, merged, db.get(activity_models.Activity, kept.id)

    def test_the_strava_description_is_not_carried_and_the_owners_fields_are(self, db):
        owner = make_user(db, timezone="UTC")
        gear = make_gear(db, owner.id)

        plan, merged, kept = self._merge_pair(
            db, owner, description="From Strava", private_notes="Felt great", gear_ids=[gear.id]
        )

        assert (plan.conflicts, merged) == ((), True)
        assert (kept.description, kept.private_notes, kept.gear_ids) == (None, "Felt great", [gear.id])

    def test_a_strava_description_unlike_the_kept_ones_is_no_conflict_and_the_kept_one_stays(self, db):
        owner = make_user(db, timezone="UTC")

        plan, merged, kept = self._merge_pair(db, owner, kept_description="Race day", description="From Strava")

        assert (plan.conflicts, merged) == ((), True)
        assert kept.description == "Race day"

    def test_two_live_strava_copies_merge_as_any_pair_since_the_kept_one_stays_its_owners_only(self, db):
        owner = make_user(db, timezone="UTC")

        plan, merged, kept = self._merge_pair(db, owner, kept_source=self._strava("8"), description="From Strava")

        assert (plan.conflicts, merged) == ((), True)
        assert kept.description == "From Strava"
