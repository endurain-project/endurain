"""The scheduled calorie sweep, run as the scheduler runs it: the entry point opens its own session."""

import core.scheduler as core_scheduler
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.activities.activity_calories.scheduled_jobs as calories_jobs
from tests._factories.activities import make_activity
from tests._factories.health import make_health_weight
from tests._factories.users import make_user


def test_the_entry_point_estimates_the_activities_without_calories(db):
    user = make_user(db)
    make_health_weight(db, user.id)
    activity = make_activity(db, user.id)

    calories_jobs.run_calorie_sweep()

    db.expire_all()
    row = db.get(activity_models.Activity, activity.id)
    assert (row.calories, row.calories_method) == (735, activity_constants.CaloriesMethod.MET.stored)


def test_the_recurring_job_runs_daily_under_the_sweep_lock():
    [job] = calories_jobs.recurring_jobs()

    assert job.func is calories_jobs.run_calorie_sweep
    assert (job.minutes, job.lock_name) == (24 * 60, calories_jobs.SWEEP_LOCK_NAME)


def test_a_one_shot_sweep_is_queued_on_the_scheduler_under_a_fixed_id_and_the_lock():
    job_id = "endurain_calorie_sweep_oneshot"
    try:
        calories_jobs.schedule_calorie_sweep()

        job = core_scheduler.scheduler.get_job(job_id)
        assert job.func is core_scheduler.run_locked_job
        assert job.args == (calories_jobs.SWEEP_LOCK_NAME, calories_jobs.run_calorie_sweep)
    finally:
        core_scheduler.scheduler.remove_job(job_id)
