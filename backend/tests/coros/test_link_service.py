"""Tests for the background COROS link worker."""

import uuid
from unittest.mock import MagicMock, patch

from jasil.backends.state_memory import MemoryState

import core.exceptions as core_exceptions
import core.job_status as core_job_status
import modules.coros.audit_actions as coros_audit_actions
import modules.coros.link_service as coros_link_service
import modules.coros.link_state_store as coros_link_state_store

USER_ID = uuid.uuid4()
JOB_ID = uuid.uuid4()


def test_run_link_records_success():
    states = MagicMock()
    with (
        patch.object(coros_link_service.coros_service, "complete_link_and_queue_initial_sync") as complete,
        patch.object(coros_link_service.core_database, "SessionLocal") as session,
    ):
        session.return_value.__enter__.return_value = MagicMock()
        coros_link_service.run_link(USER_ID, JOB_ID, "code", "state", MagicMock(), states, MagicMock())

    complete.assert_called_once()
    assert [call.args[2] for call in states.set_status.call_args_list] == [
        core_job_status.JobState.RUNNING,
        core_job_status.JobState.SUCCEEDED,
    ]


def test_run_link_records_an_invalid_state():
    states = MagicMock()
    with (
        patch.object(
            coros_link_service.coros_service,
            "complete_link_and_queue_initial_sync",
            side_effect=core_exceptions.InvalidInputError("bad state"),
        ),
        patch.object(coros_link_service.core_database, "SessionLocal") as session,
    ):
        session.return_value.__enter__.return_value = MagicMock()
        coros_link_service.run_link(USER_ID, JOB_ID, "code", "state", MagicMock(), states, MagicMock())

    states.set_status.assert_called_with(
        USER_ID, JOB_ID, core_job_status.JobState.FAILED, coros_audit_actions.LinkFailureReason.INVALID_STATE
    )


def test_link_state_store_reads_the_recorded_status():
    store = coros_link_state_store.CorosLinkStateStore(MemoryState())
    job = store.begin(USER_ID, conflict="busy")
    store.set_status(USER_ID, job.id, core_job_status.JobState.SUCCEEDED)

    found = store.read_job(job)

    assert found is not None
    assert found[1].status is core_job_status.JobState.SUCCEEDED
