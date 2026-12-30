"""The ``activity.updated`` event of an activity that takes the values of a fresh analysis, on PostgreSQL."""

import pytest

import modules.activities.activity.events as activity_events
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.serializers as activity_serializers
from tests._factories.activities import make_activity, make_parsed_activity
from tests._factories.users import make_user


@pytest.fixture
def owner(db):
    return make_user(db, timezone="UTC")


def _derived(parsed) -> set[str]:
    return set(activity_serializers.to_derived_values(parsed))


class TestARecomputedActivity:
    def test_publishes_the_derived_columns_the_version_of_the_analysis_and_the_start(self, db, owner, published):
        activity = make_activity(db, owner.id)
        better = make_parsed_activity(owner.id, calories=700).activity
        published[activity_events.ACTIVITY_UPDATED].clear()

        assert activity_integration.apply_recomputed_analysis(activity.id, better, 2, take_text=False, db=db)
        db.commit()

        [event] = published[activity_events.ACTIVITY_UPDATED]
        assert event.source == "ingest:recompute"
        assert event.payload["activity_id"] == str(activity.id)
        assert event.payload["user_id"] == str(owner.id)
        assert event.payload["changed_fields"] == sorted({*_derived(better), "analysis_version", "start_time"})

    @pytest.mark.parametrize("recorded", [{}, {"workout_rpe": 50}, {"workout_rpe": 50, "workout_feeling": 20}])
    def test_names_a_rating_only_when_the_source_records_it(self, db, owner, published, recorded):
        activity = make_activity(db, owner.id)
        better = make_parsed_activity(owner.id, **{"workout_rpe": None, "workout_feeling": None, **recorded}).activity
        published[activity_events.ACTIVITY_UPDATED].clear()

        assert activity_integration.apply_recomputed_analysis(activity.id, better, 2, take_text=False, db=db)
        db.commit()

        [event] = published[activity_events.ACTIVITY_UPDATED]
        assert event.payload["changed_fields"] == sorted(
            {*_derived(better), "analysis_version", "start_time", *recorded}
        )

    def test_that_takes_the_text_of_the_source_also_names_the_name_description_and_version(self, db, owner, published):
        activity = make_activity(db, owner.id)
        better = make_parsed_activity(owner.id).activity
        published[activity_events.ACTIVITY_UPDATED].clear()

        assert activity_integration.apply_recomputed_analysis(activity.id, better, 2, take_text=True, db=db)
        db.commit()

        [event] = published[activity_events.ACTIVITY_UPDATED]
        assert event.payload["changed_fields"] == sorted(
            {*_derived(better), "analysis_version", "start_time", "description", "name", "version"}
        )

    def test_of_another_owner_publishes_nothing(self, db, owner, published):
        activity = make_activity(db, owner.id)
        stranger = make_user(db, timezone="UTC")
        better = make_parsed_activity(stranger.id).activity
        published[activity_events.ACTIVITY_UPDATED].clear()

        assert not activity_integration.apply_recomputed_analysis(activity.id, better, 2, take_text=False, db=db)
        db.commit()

        assert published[activity_events.ACTIVITY_UPDATED] == []


class TestAReprocessedActivity:
    def test_publishes_the_derived_columns_and_the_version_of_the_analysis_only(self, db, owner, published):
        activity = make_activity(db, owner.id)
        parsed = make_parsed_activity(owner.id, calories=700).activity
        published[activity_events.ACTIVITY_UPDATED].clear()

        assert activity_integration.apply_reprocessed_analysis(activity.id, parsed, 2, None, db)
        db.commit()

        [event] = published[activity_events.ACTIVITY_UPDATED]
        assert event.source == "migration:reprocess"
        assert event.payload["changed_fields"] == sorted({*_derived(parsed), "analysis_version"})

    def test_never_names_the_ratings_the_file_records(self, db, owner, published):
        activity = make_activity(db, owner.id)
        parsed = make_parsed_activity(owner.id, workout_rpe=50, workout_feeling=20).activity
        published[activity_events.ACTIVITY_UPDATED].clear()

        assert activity_integration.apply_reprocessed_analysis(activity.id, parsed, 2, None, db)
        db.commit()

        [event] = published[activity_events.ACTIVITY_UPDATED]
        assert not {"workout_rpe", "workout_feeling"} & set(event.payload["changed_fields"])

    def test_refused_because_the_activity_is_already_analysed_publishes_nothing(self, db, owner, published):
        activity = make_activity(db, owner.id)
        parsed = make_parsed_activity(owner.id).activity
        assert activity_integration.apply_reprocessed_analysis(activity.id, parsed, 2, None, db)
        db.commit()
        published[activity_events.ACTIVITY_UPDATED].clear()

        assert not activity_integration.apply_reprocessed_analysis(activity.id, parsed, 2, None, db)
        db.commit()

        assert published[activity_events.ACTIVITY_UPDATED] == []
