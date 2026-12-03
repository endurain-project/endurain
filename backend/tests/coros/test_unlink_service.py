"""Tests for the queued COROS unlink."""

import uuid
from unittest.mock import MagicMock, patch

import jasil.testing as jasil_testing
from jasil.backends.state_memory import MemoryState

import core.config as core_config
import core.job_status as core_job_status
import modules.coros.audit_actions as coros_audit_actions
import modules.coros.constants as coros_constants
import modules.coros.sync_state_store as coros_sync_state_store
import modules.coros.unlink_service as coros_unlink_service

USER_ID = uuid.uuid4()


def test_request_unlink_queues_without_durable_jobs():
    states = coros_sync_state_store.CorosSyncStateStore(MemoryState())
    verify = MagicMock()
    db = MagicMock()
    with (
        patch.object(core_config.settings, "JOBS_ENABLED", False),
        patch.object(coros_unlink_service._sync_pool, "submit") as submit,
        jasil_testing.capture_audit() as audit,
    ):
        status = coros_unlink_service.request_unlink(USER_ID, MagicMock(), verify, states, db)

    verify.assert_called_once()
    assert status.status is core_job_status.JobState.QUEUED
    submit.assert_called_once()
    audit.assert_not_audited(coros_audit_actions.ACCOUNT_UNLINK.id)


def test_run_unlink_records_success():
    states = coros_sync_state_store.CorosSyncStateStore(MemoryState())
    job = states.begin(USER_ID, coros_constants.SyncKind.UNLINK, conflict="busy")
    payload = MagicMock(user_id=USER_ID, job_id=job.id)
    with (
        patch.object(coros_unlink_service.coros_service, "unlink_account") as unlink,
        patch.object(coros_unlink_service.core_database, "SessionLocal") as session,
    ):
        session.return_value.__enter__.return_value = MagicMock()
        coros_unlink_service.run_unlink(payload, states)

    unlink.assert_called_once()
    found = states.get(USER_ID, coros_constants.SyncKind.UNLINK)
    assert found is not None
    assert found.status is core_job_status.JobState.SUCCEEDED


def test_a_dead_lettered_unlink_is_audited_once():
    states = coros_sync_state_store.CorosSyncStateStore(MemoryState())
    job = states.begin(USER_ID, coros_constants.SyncKind.UNLINK, conflict="busy")
    payload = MagicMock(user_id=USER_ID, job_id=job.id)

    with jasil_testing.capture_audit() as audit:
        coros_unlink_service.close_dead_lettered_unlink(payload, states)

    audit.assert_audited(
        coros_audit_actions.ACCOUNT_UNLINK.id,
        outcome="failure",
        target_type="user",
        target_id=str(USER_ID),
        target_owner_id=str(USER_ID),
    )
    assert len(audit.matching(coros_audit_actions.ACCOUNT_UNLINK.id)) == 1
    found = states.get(USER_ID, coros_constants.SyncKind.UNLINK)
    assert found is not None
    assert found.status is core_job_status.JobState.FAILED


def test_a_finished_unlink_is_not_audited_again():
    states = coros_sync_state_store.CorosSyncStateStore(MemoryState())
    job = states.begin(USER_ID, coros_constants.SyncKind.UNLINK, conflict="busy")
    states.set_status(USER_ID, coros_constants.SyncKind.UNLINK, core_job_status.JobState.FAILED, job_id=job.id)
    payload = MagicMock(user_id=USER_ID, job_id=job.id)

    with jasil_testing.capture_audit() as audit:
        coros_unlink_service.close_dead_lettered_unlink(payload, states)

    audit.assert_not_audited(coros_audit_actions.ACCOUNT_UNLINK.id)
