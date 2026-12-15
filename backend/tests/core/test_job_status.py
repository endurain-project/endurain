"""The job state groups every store reads."""

import core.job_status as core_job_status


def test_pending_and_terminal_states_split_the_vocabulary():
    assert {core_job_status.JobState.QUEUED, core_job_status.JobState.RUNNING} == core_job_status.PENDING_STATES
    assert set(core_job_status.JobState) == core_job_status.PENDING_STATES | core_job_status.TERMINAL_STATES
    assert not core_job_status.PENDING_STATES & core_job_status.TERMINAL_STATES
