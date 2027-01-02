"""Tests for the process-local activity contributor registry."""

import uuid
from datetime import date
from unittest.mock import MagicMock

import pytest

import module_registry
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
import modules.activities.contributor_registry as contributor_registry
import modules.activities.contributors as contributors


@pytest.fixture(autouse=True)
def _reset_contributors():
    """Isolate registry mutations and restore app composition afterward."""
    contributor_registry.clear()
    yield
    module_registry.configure_activity_contributors()


def test_duplicate_key_replaces_in_place() -> None:
    """A same-key registration is idempotent and keeps deterministic order."""
    first = contributors.ActivityIngestionContributor("streams", MagicMock(), MagicMock())
    laps = contributors.ActivityIngestionContributor("laps", MagicMock(), MagicMock())
    replacement = contributors.ActivityIngestionContributor("streams", MagicMock(), MagicMock())

    contributor_registry.register_activity_ingestion(first)
    contributor_registry.register_activity_ingestion(laps)
    contributor_registry.register_activity_ingestion(replacement)

    assert contributor_registry.activity_ingestion_contributors() == (replacement, laps)
    assert contributor_registry.get_activity_ingestion_contributor("streams") is replacement


def test_all_contributor_kinds_have_ordered_accessors() -> None:
    """Each contributor kind preserves registration order independently."""
    activity = contributors.ActivityIngestionContributor("laps", MagicMock(), MagicMock())
    profile_activity = contributors.ProfileActivityContributor(
        "media",
        "data/activity_media.json",
        "activity_media",
        False,
        MagicMock(),
        MagicMock(),
    )

    contributor_registry.register_activity_ingestion(activity)
    contributor_registry.register_profile_activity(profile_activity)
    contributor_registry.mark_profile_installed()

    assert contributor_registry.activity_ingestion_contributors() == (activity,)
    assert contributor_registry.profile_activity_contributors() == (profile_activity,)


def test_clear_removes_every_contributor_kind() -> None:
    """Composition reset removes contributors from every registry."""
    contributor_registry.register_activity_ingestion(
        contributors.ActivityIngestionContributor("laps", MagicMock(), MagicMock())
    )

    contributor_registry.mark_profile_installed()

    contributor_registry.clear()

    assert contributor_registry.activity_ingestion_contributors() == ()
    with pytest.raises(RuntimeError, match="configure_activity_contributors"):
        contributor_registry.profile_activity_contributors()


def test_profile_accessors_fail_until_composition_installs_them() -> None:
    """A profile export or import must not silently drop the activity sections."""
    with pytest.raises(RuntimeError, match="configure_activity_contributors"):
        contributor_registry.profile_activity_contributors()


def test_composition_installs_the_profile_contributors() -> None:
    module_registry.configure_activity_contributors()

    assert contributor_registry.profile_activity_contributors()


def test_composition_installs_the_calorie_operations(db) -> None:
    """Both API and worker composition install the operations trim uses."""
    module_registry.configure_activity_contributors()

    contributor_registry.stage_estimated_calories(uuid.uuid4(), uuid.uuid4(), db)


def _summary(activity_id: uuid.UUID) -> activity_schema.ActivitySocialSummary:
    return activity_schema.ActivitySocialSummary(like_count=1, comment_count=2)


def test_the_social_resolver_answers_for_the_activities_it_is_given() -> None:
    """The registry hands the activities, the viewer and the session to the installed resolver."""
    activity, viewer, db = MagicMock(id=uuid.uuid4()), uuid.uuid4(), MagicMock()
    resolver = MagicMock(return_value={activity.id: _summary(activity.id)})

    contributor_registry.register_social_resolver(resolver)

    assert contributor_registry.resolve_social([activity], viewer, db) == {activity.id: _summary(activity.id)}
    resolver.assert_called_once_with([activity], viewer, db)


def test_resolving_social_without_activities_does_not_call_the_resolver() -> None:
    """An empty page needs no summary, so the resolver is not asked."""
    resolver = MagicMock()
    contributor_registry.register_social_resolver(resolver)

    assert contributor_registry.resolve_social([], uuid.uuid4(), MagicMock()) == {}
    resolver.assert_not_called()


def test_resolving_social_without_a_resolver_is_empty() -> None:
    """A composition that installs no social subsystem leaves the summaries out."""
    assert contributor_registry.resolve_social([MagicMock(id=uuid.uuid4())], uuid.uuid4(), MagicMock()) == {}


def test_clear_removes_the_social_resolver() -> None:
    """Composition reset removes the social resolver too."""
    contributor_registry.register_social_resolver(MagicMock())

    contributor_registry.clear()

    assert contributor_registry.resolve_social([MagicMock(id=uuid.uuid4())], uuid.uuid4(), MagicMock()) == {}


def _record(activity_id: uuid.UUID) -> activity_schema.ActivityRecordEmbedded:
    return activity_schema.ActivityRecordEmbedded(record_type="run_5k", activity_id=activity_id, rank_when_set=1)


def test_the_records_resolver_answers_for_the_activities_it_is_given_until_cleared() -> None:
    """The registry hands the activities, the viewer and the session to the installed resolver."""
    activity, viewer, db = MagicMock(id=uuid.uuid4()), uuid.uuid4(), MagicMock()
    resolver = MagicMock(return_value={activity.id: [_record(activity.id)]})

    contributor_registry.register_records_resolver(resolver)

    assert contributor_registry.resolve_records([activity], viewer, db) == {activity.id: [_record(activity.id)]}
    resolver.assert_called_once_with([activity], viewer, db)

    contributor_registry.clear()

    assert contributor_registry.resolve_records([activity], viewer, db) == {}


def test_resolving_records_without_activities_does_not_call_the_resolver() -> None:
    """An empty page needs no places, so the resolver is not asked."""
    resolver = MagicMock()
    contributor_registry.register_records_resolver(resolver)

    assert contributor_registry.resolve_records([], uuid.uuid4(), MagicMock()) == {}
    resolver.assert_not_called()


def test_the_completed_goals_resolver_answers_for_the_activities_it_is_given_until_cleared() -> None:
    """The registry hands the activities, the viewer and the session to the installed resolver."""
    activity, viewer, db = MagicMock(id=uuid.uuid4()), uuid.uuid4(), MagicMock()
    goal = activity_schema.ActivityCompletedGoalEmbedded(interval="weekly", activity_type="run", goal_type="distance")
    resolver = MagicMock(return_value={activity.id: [goal]})

    contributor_registry.register_completed_goals_resolver(resolver)

    assert contributor_registry.resolve_completed_goals([activity], viewer, db) == {activity.id: [goal]}
    assert contributor_registry.resolve_completed_goals([], viewer, db) == {}
    resolver.assert_called_once_with([activity], viewer, db)

    contributor_registry.clear()

    assert contributor_registry.resolve_completed_goals([activity], viewer, db) == {}


def test_calorie_operations_are_delegated() -> None:
    """Trim reads estimates and stages settlement through the installed operations."""
    estimate = contributors.CalorieEstimate(calories=123, method=activity_constants.CaloriesMethod.MET)
    estimator, stager = MagicMock(return_value=estimate), MagicMock()
    contributor_registry.register_calorie_operations(contributors.CalorieOperations(estimator, stager))
    owner_id, activity_id, db = uuid.uuid4(), uuid.uuid4(), MagicMock()

    result = contributor_registry.estimate_calories(
        owner_id,
        activity_type=activity_constants.ActivityType.RUN,
        active_seconds=30.0,
        average_power=None,
        average_hr=None,
        local_date=date(2026, 12, 27),
        db=db,
    )
    contributor_registry.stage_estimated_calories(activity_id, owner_id, db)

    assert result == estimate
    estimator.assert_called_once_with(
        owner_id,
        activity_type=activity_constants.ActivityType.RUN,
        active_seconds=30.0,
        average_power=None,
        average_hr=None,
        local_date=date(2026, 12, 27),
        db=db,
    )
    stager.assert_called_once_with(activity_id, owner_id, db)


def test_calorie_operations_fail_until_composition_installs_them() -> None:
    """A missing calorie registration cannot silently leave trimmed activities unsettled."""
    with pytest.raises(RuntimeError, match="configure_activity_contributors"):
        contributor_registry.estimate_calories(
            uuid.uuid4(),
            activity_type=activity_constants.ActivityType.RUN,
            active_seconds=30.0,
            average_power=None,
            average_hr=None,
            local_date=date(2026, 12, 27),
            db=MagicMock(),
        )
    with pytest.raises(RuntimeError, match="configure_activity_contributors"):
        contributor_registry.stage_estimated_calories(uuid.uuid4(), uuid.uuid4(), MagicMock())
