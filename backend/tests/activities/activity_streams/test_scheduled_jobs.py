"""The scheduled track overview backfill, run as the scheduler runs it: the entry point opens its own session."""

from sqlalchemy import select, update

import core.scheduler as core_scheduler
import modules.activities.activity_streams.models as activity_streams_models
import modules.activities.activity_streams.scheduled_jobs as scheduled_jobs
from tests._factories.activities import make_activity, make_samples
from tests._factories.users import make_user

_SAMPLES = activity_streams_models.ActivitySamples


def test_the_backfill_entry_point_fills_the_missing_overviews(committed_sessions):
    with committed_sessions() as db:
        activity = make_activity(db, make_user(db).id)
        make_samples(db, activity, [0, 1000], latitude=[45.0, 45.01], longitude=[6.0, 6.01])
        db.execute(update(_SAMPLES).values(track_overview=None))
        db.commit()

    scheduled_jobs.fill_missing_track_overviews()

    with committed_sessions() as db:
        overview = db.scalar(select(_SAMPLES.track_overview).where(_SAMPLES.activity_id == activity.id))
    assert overview == "_atqG_{rc@o}@o}@"


def test_the_backfill_recurs_hourly_under_its_lock():
    (job,) = scheduled_jobs.recurring_jobs()

    assert (job.func, job.minutes, job.lock_name) == (
        scheduled_jobs.fill_missing_track_overviews,
        60,
        scheduled_jobs.TRACK_OVERVIEW_BACKFILL_LOCK_NAME,
    )


def test_startup_queues_one_pass_under_the_same_lock():
    job_id = "endurain_fill_missing_track_overviews_oneshot"
    try:
        scheduled_jobs.schedule_missing_track_overviews()

        job = core_scheduler.scheduler.get_job(job_id)
        assert (job.func, job.args) == (
            core_scheduler.run_locked_job,
            (scheduled_jobs.TRACK_OVERVIEW_BACKFILL_LOCK_NAME, scheduled_jobs.fill_missing_track_overviews),
        )
    finally:
        core_scheduler.scheduler.remove_job(job_id)
