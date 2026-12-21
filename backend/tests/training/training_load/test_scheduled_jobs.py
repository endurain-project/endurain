"""The scheduled training effort sweep, run as the scheduler runs it: the entry point opens its own session."""

import pytest

import core.exceptions as core_exceptions
import modules.activities.activity_streams.integration_service as streams_integration
import modules.training.training_load.constants as constants
import modules.training.training_load.crud as crud
import modules.training.training_load.models as models
import modules.training.training_load.scheduled_jobs as jobs
import modules.training.training_load.service as service
import modules.training.training_load.subscriber_registry as registry
from tests._factories.activities import make_activity, make_samples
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


def test_the_recurring_job_runs_hourly_under_the_sweep_lock():
    [job] = jobs.recurring_jobs()

    assert job.func is jobs.run_effort_sweep
    assert (job.minutes, job.lock_name) == (60, jobs.SWEEP_LOCK_NAME)


def test_a_pass_settles_at_most_the_cap_and_the_next_pass_takes_the_rest(db, user, monkeypatch):
    monkeypatch.setattr(constants, "SWEEP_MAX_SETTLES", 2)
    activities = [_with_samples(db, user) for _ in range(5)]

    jobs.run_effort_sweep()
    assert sum(_effort(db, activity) is not None for activity in activities) == 2

    jobs.run_effort_sweep()
    jobs.run_effort_sweep()
    assert all(_effort(db, activity) is not None for activity in activities)


def test_failures_count_toward_the_cap(db, user, monkeypatch):
    monkeypatch.setattr(constants, "SWEEP_MAX_SETTLES", 2)
    activities = [_with_samples(db, user) for _ in range(4)]
    attempted = []

    def failing(activity_id, session):
        attempted.append(activity_id)
        raise core_exceptions.ProcessingError("unexpected")

    monkeypatch.setattr(service, "settle_effort", failing)

    jobs.run_effort_sweep()

    assert len(attempted) == 2
    assert all(_effort(db, activity) is None for activity in activities)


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
