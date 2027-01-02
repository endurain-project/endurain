"""The scheduled training effort and load sweeps, run as the scheduler runs them: each entry point opens its session."""

import dataclasses
from datetime import UTC, datetime, timedelta

import jasil.runtime as platform_runtime
import pytest

import core.exceptions as core_exceptions
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_streams.integration_service as streams_integration
import modules.training.training_load.constants as constants
import modules.training.training_load.crud as crud
import modules.training.training_load.models as models
import modules.training.training_load.recompute_claim_store as recompute_claim_store
import modules.training.training_load.scheduled_jobs as jobs
import modules.training.training_load.service as service
import modules.training.training_load.subscriber_registry as registry
import modules.training.training_load.subscribers as subscribers
from tests._factories.activities import make_activity, make_samples, set_activity_trim_window
from tests._factories.training import make_effort


def _with_samples(db, user, heart_rate: float = 150.0):
    activity = make_activity(db, user.id)
    make_samples(db, activity, [0, 1000, 2000, 3000, 4000], heart_rate=[heart_rate] * 5)
    return activity


def _effort(db, activity):
    return crud.get_efforts([activity.id], db).get(activity.id)


def test_the_sweep_fills_the_activities_without_an_effort(db, user):
    activities = [_with_samples(db, user), _with_samples(db, user)]

    jobs.run_effort_sweep()

    assert all(_effort(db, activity) is not None for activity in activities)


def test_the_sweep_recomputes_an_effort_of_an_older_version(db, user, monkeypatch):
    activity = _with_samples(db, user)
    make_effort(db, activity, hr_min_bpm=90, hr_seconds=(1.0,), normalized_graded_speed=None)
    monkeypatch.setattr(constants, "EFFORT_VERSION", constants.EFFORT_VERSION + 1)

    jobs.run_effort_sweep()

    assert _effort(db, activity).hr_min_bpm == 150


def test_the_sweep_leaves_a_current_effort_alone(db, user):
    activity = _with_samples(db, user)
    kept = make_effort(db, activity, hr_min_bpm=90, hr_seconds=(1.0,), normalized_graded_speed=None)

    jobs.run_effort_sweep()

    assert _effort(db, activity) == kept


def test_the_sweep_settles_again_an_effort_computed_from_samples_replaced_since(db, user):
    activity = _with_samples(db, user)
    make_effort(db, activity, hr_min_bpm=90, hr_seconds=(1.0,), normalized_graded_speed=None)
    streams_integration.samples_ingestion_contributor().clear(activity.id, db)
    make_samples(db, activity, [0, 1000, 2000, 3000, 4000], heart_rate=[170.0] * 5)
    db.commit()

    jobs.run_effort_sweep()

    assert _effort(db, activity).hr_min_bpm == 170


def test_the_sweep_settles_an_effort_without_a_stamp(db, user):
    activity = _with_samples(db, user)
    make_effort(db, activity, hr_min_bpm=90, hr_seconds=(1.0,), normalized_graded_speed=None)
    row = db.get(models.TrainingActivityEffort, activity.id)
    row.samples_stored_at = None
    db.commit()

    jobs.run_effort_sweep()

    assert _effort(db, activity).hr_min_bpm == 150


def test_the_sweep_settles_an_effort_computed_before_the_activity_was_trimmed(db, user):
    activity = _with_samples(db, user)
    make_effort(db, activity, hr_min_bpm=90, hr_seconds=(1.0,), normalized_graded_speed=None)
    set_activity_trim_window(db, activity.id, 1000, 3000)
    db.commit()

    jobs.run_effort_sweep()

    assert _effort(db, activity).trim_window == (1000, 3000)


def test_the_sweep_settles_an_effort_whose_recorded_trim_bounds_differ(db, user):
    activity = _with_samples(db, user)
    make_effort(db, activity, hr_min_bpm=90, hr_seconds=(1.0,), normalized_graded_speed=None)
    set_activity_trim_window(db, activity.id, 1000, 3000)
    db.commit()
    effort = streams_integration.training_effort_of(activity, db)
    assert effort is not None
    crud.upsert_effort(activity.id, user.id, dataclasses.replace(effort, trim_window=(2000, 3000)), db)
    set_activity_trim_window(db, activity.id, 1000, 3000)
    db.commit()

    jobs.run_effort_sweep()

    assert _effort(db, activity).trim_window == (1000, 3000)


def test_the_sweep_settles_an_effort_after_the_activitys_trim_is_cleared(db, user):
    activity = make_activity(db, user.id, trim_start_ms=1000, trim_end_ms=3000)
    make_samples(db, activity, [0, 1000, 3000, 5000], heart_rate=[100.0, 150.0, 160.0, 200.0])
    set_activity_trim_window(db, activity.id, 1000, 3000)
    jobs.run_effort_sweep()
    set_activity_trim_window(db, activity.id, None, None)
    db.commit()
    activity = activity_integration.get_activity(activity.id, db)
    assert activity is not None

    jobs.run_effort_sweep()

    assert _effort(db, activity).trim_window is None


def test_a_failure_on_one_activity_does_not_stop_the_others(db, user, monkeypatch, caplog):
    first, failing, last = (_with_samples(db, user) for _ in range(3))
    real = service.settle_effort

    def flaky(activity_id, session):
        if activity_id == failing.id:
            raise core_exceptions.ProcessingError("unexpected")
        return real(activity_id, session)

    monkeypatch.setattr(service, "settle_effort", flaky)

    with caplog.at_level("INFO"):
        jobs.run_effort_sweep()

    assert (_effort(db, first) is not None, _effort(db, failing), _effort(db, last) is not None) == (True, None, True)
    [done] = [record for record in caplog.records if record.getMessage() == "Training effort sweep complete"]
    assert (done.settled, done.failed) == (2, 1)
    assert any(record.exc_info for record in caplog.records)


def test_the_recurring_jobs_run_hourly_each_under_its_lock():
    efforts, loads = jobs.recurring_jobs()

    assert (efforts.func, efforts.minutes, efforts.lock_name) == (jobs.run_effort_sweep, 60, jobs.SWEEP_LOCK_NAME)
    assert (loads.func, loads.minutes, loads.lock_name) == (jobs.run_load_sweep, 60, jobs.LOAD_SWEEP_LOCK_NAME)


def test_a_pass_settles_more_than_two_hundred(db, user):
    activities = [make_activity(db, user.id) for _ in range(201)]
    for activity in activities:
        make_samples(db, activity, [0, 1000], heart_rate=[150.0] * 2)

    jobs.run_effort_sweep()

    assert len(crud.get_efforts([activity.id for activity in activities], db)) == 201


def test_a_pass_stops_once_its_time_budget_is_spent_and_the_next_pass_goes_on(db, user, monkeypatch):
    monkeypatch.setattr(constants, "EFFORT_SWEEP_TIME_BUDGET_SECONDS", 0.0)
    activities = [_with_samples(db, user) for _ in range(3)]

    jobs.run_effort_sweep()
    assert sum(_effort(db, activity) is not None for activity in activities) == 1

    jobs.run_effort_sweep()
    jobs.run_effort_sweep()
    assert all(_effort(db, activity) is not None for activity in activities)


def test_a_failing_activity_is_attempted_once_in_a_pass(db, user, monkeypatch):
    activities = [_with_samples(db, user) for _ in range(3)]
    attempted = []

    def failing(activity_id, session):
        attempted.append(activity_id)
        raise core_exceptions.ProcessingError("unexpected")

    monkeypatch.setattr(service, "settle_effort", failing)

    jobs.run_effort_sweep()

    assert sorted(attempted) == sorted(activity.id for activity in activities)


@pytest.mark.parametrize(
    "subscriber_id", ["training_load.settle_effort_created", "training_load.settle_effort_updated"]
)
def test_the_sweep_is_the_net_of_both_subscribers(subscriber_id):
    assert {net.subscriber_id: net.backfill for net in registry.DURABLE_SUBSCRIBER_NETS}[subscriber_id] is (
        jobs.run_effort_sweep
    )


def test_an_activity_whose_samples_hold_no_effort_is_settled_once(db, user, monkeypatch):
    activity = make_activity(db, user.id)
    make_samples(db, activity, [0, 1000], power=[100.0, 100.0])
    settled = []
    real = service.settle_effort
    monkeypatch.setattr(
        service, "settle_effort", lambda activity_id, session: settled.append(activity_id) or real(activity_id, session)
    )

    jobs.run_effort_sweep()
    jobs.run_effort_sweep()

    assert settled == [activity.id]
    assert _effort(db, activity) is not None


def _computation(db, user_id):
    return db.get(models.TrainingLoadComputation, user_id, populate_existing=True)


class TestLoadSweep:
    def test_it_recomputes_the_pending_users(self, db, user):
        activity = _with_samples(db, user)
        service.request_recompute(user.id, db)

        jobs.run_load_sweep()

        assert set(crud.get_daily_loads(user.id, None, db)) == {activity.start_time.date()}
        assert not crud.get_computation(user.id, db).pending

    def test_it_refreshes_a_user_computed_longer_ago_than_the_interval(self, db, user):
        activity = _with_samples(db, user)
        _computation(db, user.id).computed_at = datetime.now(UTC) - constants.REFRESH_INTERVAL - timedelta(hours=1)
        db.commit()

        jobs.run_load_sweep()

        assert set(crud.get_daily_loads(user.id, None, db)) == {activity.start_time.date()}

    def test_it_leaves_a_user_computed_recently_alone(self, db, user):
        _with_samples(db, user)
        db.commit()

        jobs.run_load_sweep()

        assert crud.get_daily_loads(user.id, None, db) == {}

    def test_a_failure_on_one_user_is_logged_and_the_sweep_moves_on(self, db, user, other, monkeypatch, app_log):
        for each in (user, other):
            _with_samples(db, each)
            service.request_recompute(each.id, db)
        compute = service._daily_loads_through

        def fail_for_user(user_id, end, session):
            if user_id == user.id:
                raise core_exceptions.NotFoundError("User not found")
            return compute(user_id, end, session)

        monkeypatch.setattr(service, "_daily_loads_through", fail_for_user)

        jobs.run_load_sweep()

        assert crud.get_computation(user.id, db).pending
        assert not crud.get_computation(other.id, db).pending
        assert "Could not recompute a user's daily training loads" in app_log.text

    def test_it_stops_once_the_time_budget_is_spent_with_the_user_it_is_on_finished(self, db, user, other):
        for each in (user, other):
            service.request_recompute(each.id, db)
        claims = recompute_claim_store.RecomputeClaimStore(platform_runtime.get_active_platform().state)

        assert service.sweep_loads(claims, 0.0, db) == (1, 0)
        assert [crud.get_computation(each.id, db).pending for each in (user, other)].count(True) == 1

    def test_the_recompute_subscribers_are_repaired_by_the_load_sweep(self):
        nets = {net.subscriber_id: net.backfill for net in registry.DURABLE_SUBSCRIBER_NETS}

        assert {nets[subscriber_id] for subscriber_id in subscribers.RECOMPUTE_SUBSCRIBER_IDS} == {jobs.run_load_sweep}
