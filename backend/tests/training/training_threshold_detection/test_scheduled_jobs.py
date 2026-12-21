"""The scheduled detection sweep, run as the scheduler runs it: the entry point opens its own session."""

from datetime import UTC, date, datetime

import modules.training.training_threshold_detection.scheduled_jobs as detection_jobs
import modules.training.training_thresholds.crud as training_thresholds_crud
from tests._factories.activities import make_activity_at, make_samples
from tests._factories.users import make_user


def test_the_entry_point_detects_the_thresholds_of_every_owner(db):
    user = make_user(db, timezone="UTC")
    offsets = list(range(0, 3_600_001, 60_000))
    for start in (datetime(2024, 2, 26, 8, tzinfo=UTC), datetime(2024, 3, 4, 8, tzinfo=UTC)):
        run = make_activity_at(db, user.id, start)
        make_samples(db, run, offsets, heart_rate=[150.0] * len(offsets))

    detection_jobs.run_detection_sweep()

    rows = training_thresholds_crud.list_thresholds(user.id, db)
    assert {(row.metric.value, row.value, row.effective_from, row.activity_id) for row in rows} == {
        ("max_hr", 150, date(2024, 3, 4), run.id),
        ("threshold_hr", 150, date(2024, 3, 4), run.id),
    }


def test_the_recurring_job_runs_daily_under_the_sweep_lock():
    [job] = detection_jobs.recurring_jobs()

    assert job.func is detection_jobs.run_detection_sweep
    assert (job.minutes, job.lock_name) == (24 * 60, detection_jobs.SWEEP_LOCK_NAME)
    assert detection_jobs.SWEEP_LOCK_NAME == "threshold_detection_sweep"
