"""Queued Strava gear syncs and unlinks run off the request, once per user, and record their outcome."""

import threading
import uuid
from datetime import UTC, datetime, timedelta

import jasil.audit.models as audit_models
import jasil.jobs.models as jobs_models
import jasil.jobs.registry as jobs_registry
import jasil.runtime as platform_runtime
import pytest
from jasil.events import Event
from jasil.jobs.registry import JobHandlerRegistry
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

import core.attempt_state as core_attempt_state
import core.config as core_config
import core.database as core_database
import core.exceptions as core_exceptions
import core.local_pool as core_local_pool
import core.sync_runner as core_sync_runner
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.models as activity_ingestion_models
import modules.gears.gear.integration_service as gears_integration
import modules.integrations.strava.audit_actions as strava_audit_actions
import modules.integrations.strava.constants as strava_constants
import modules.integrations.strava.crud as strava_crud
import modules.integrations.strava.event_publishers as strava_event_publishers
import modules.integrations.strava.events as strava_events
import modules.integrations.strava.integration_service as strava_integration
import modules.integrations.strava.subscriber_registry as strava_subscriber_registry
import modules.integrations.strava.subscribers as strava_subscribers
import modules.integrations.strava.sync_service as strava_sync_service
import modules.integrations.strava.sync_state_store as strava_sync_state_store
from tests._factories import strava as strava_factories
from tests._factories.ingestion import stage_job
from tests._factories.users import PASSWORD, make_user
from tests._helpers.clock import platform_clock

_API = core_config.ROOT_PATH
_STEP_UP = {"step_up": {"current_password": PASSWORD}}
_UNLINK_AUDIT = strava_audit_actions.ACCOUNT_UNLINK.id
GEAR = strava_constants.SyncKind.GEAR
UNLINK = strava_constants.SyncKind.UNLINK
Status = strava_constants.SyncStatus


@pytest.fixture
def states():
    return strava_sync_state_store.StravaSyncStateStore(platform_runtime.get_state())


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db)
        strava_factories.link_strava(db, created.id)
        db.commit()
    return created


@pytest.fixture
def expired_user(committed_sessions):
    """A linked user whose access token has expired, so a sync refreshes it first."""
    with committed_sessions() as db:
        created = make_user(db)
        strava_factories.link_strava(db, created.id, expires_in=timedelta(minutes=-5))
        db.commit()
    return created


def _payload(user, job_id, kind=GEAR):
    return strava_events.SyncRequestedPayload(user_id=user.id, job_id=job_id, kind=kind)


def _queued_events(committed_sessions):
    with committed_sessions() as db:
        return [row.payload for row in db.scalars(select(jobs_models.EventOutbox))]


def _queued_sources(committed_sessions):
    with committed_sessions() as db:
        return [row.source for row in db.scalars(select(jobs_models.EventOutbox))]


class _FullPool(core_local_pool.BoundedPool):
    """A pool that is always full."""

    def __init__(self) -> None:
        super().__init__("full", workers=1, max_pending=1)

    def submit(self, run, /, *args, **kwargs):
        raise core_local_pool.PoolFullError("full")


def _audit(committed_sessions, action_id):
    with committed_sessions() as db:
        return list(db.scalars(select(audit_models.AuditLog).where(audit_models.AuditLog.action_id == action_id)))


def _gear_names(user_id):
    with core_database.SessionLocal() as db:
        return {gear.nickname for gear in gears_integration.get_gear_user(user_id, db)}


def _arrange_one_bike(strava):
    strava.on("GET", "/athlete", strava_factories.ok(strava_factories.athlete_payload(bikes=["b1"])))
    strava.on("GET", "/gear/b1", strava_factories.ok(strava_factories.gear_payload("b1")))


class TestRequestedOnTheDurableProfile:
    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """Every test in this class runs on the durable profile."""

    def test_a_gear_sync_is_staged_in_the_outbox_for_a_worker_and_nothing_runs_inline(
        self, committed_sessions, sign_in, user, strava
    ):
        response = sign_in(user).client.post(f"{_API}/strava/gear")

        assert response.status_code == 202, response.text
        assert (response.json()["kind"], response.json()["status"]) == ("strava_gear", "queued")
        (event,) = _queued_events(committed_sessions)
        assert (event["user_id"], event["kind"], event["job_id"]) == (str(user.id), "gear", response.json()["id"])
        assert strava.calls == []
        assert _audit(committed_sessions, _UNLINK_AUDIT) == [], "a gear sync is not audited"

    def test_an_unlink_is_staged_with_its_audit_row_in_the_same_commit(self, committed_sessions, sign_in, user):
        response = sign_in(user).client.post(f"{_API}/strava/unlink", json=_STEP_UP)

        assert response.status_code == 202, response.text
        (event,) = _queued_events(committed_sessions)
        assert event["kind"] == "unlink"
        (row,) = _audit(committed_sessions, _UNLINK_AUDIT)
        assert (row.outcome, row.actor_id, row.target_owner_id, row.details) == (
            "success",
            str(user.id),
            str(user.id),
            None,
        )

    def test_a_second_request_while_one_is_pending_is_a_conflict_that_stages_and_audits_nothing(
        self, committed_sessions, sign_in, user
    ):
        client = sign_in(user).client
        client.post(f"{_API}/strava/unlink", json=_STEP_UP)

        again = client.post(f"{_API}/strava/unlink", json=_STEP_UP)

        assert again.status_code == 409, again.text
        assert len(_queued_events(committed_sessions)) == 1
        assert len(_audit(committed_sessions, _UNLINK_AUDIT)) == 1

    def test_an_unlink_while_a_link_is_pending_is_refused_and_queues_nothing(self, sign_in, user, states):
        client = sign_in(user).client
        link = states.begin(user.id, strava_constants.SyncKind.LINK, conflict="busy")

        refused = client.post(f"{_API}/strava/unlink", json=_STEP_UP)

        assert refused.status_code == 409, refused.text
        assert refused.json()["job_id"] == str(link.id)
        assert states.get(user.id, UNLINK) is None
        states.set_status(user.id, strava_constants.SyncKind.LINK, Status.SUCCEEDED, job_id=link.id)
        assert client.post(f"{_API}/strava/unlink", json=_STEP_UP).status_code == 202

    def test_gear_and_unlink_do_not_block_each_other(self, sign_in, user):
        client = sign_in(user).client

        assert client.post(f"{_API}/strava/gear").status_code == 202
        assert client.post(f"{_API}/strava/unlink", json=_STEP_UP).status_code == 202

    def test_the_durable_handler_runs_the_staged_gear_sync_and_records_its_outcome(
        self, committed_sessions, sign_in, user, strava, states, rate_limits
    ):
        _arrange_one_bike(strava)
        job = sign_in(user).client.post(f"{_API}/strava/gear").json()
        (event,) = _queued_events(committed_sessions)

        strava_sync_service.run_sync(strava_events.SyncRequestedPayload.model_validate(event), states, rate_limits)

        assert _gear_names(user.id) == {"Road bike"}
        assert states.get(user.id, GEAR).status == Status.SUCCEEDED
        assert job["id"] == event["job_id"]


class TestDurableHandlers:
    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """The Strava handlers are registered with the durable-job registry."""

    def _event(self, user, job_id, kind=GEAR, *, retry_count=1, max_attempts=3):
        return Event(
            event_id=str(uuid.uuid4()),
            event_type=strava_events.STRAVA_SYNC_REQUESTED,
            source="test",
            timestamp="2026-01-01T00:00:00+00:00",
            payload=_payload(user, job_id, kind).model_dump(mode="json"),
            retry_count=retry_count,
            max_attempts=max_attempts,
        )

    def test_the_registered_handler_runs_the_sync_it_is_given(self, user, strava, states):
        _arrange_one_bike(strava)
        job = states.begin(user.id, GEAR, conflict="busy")
        handler = jobs_registry.registry.get(strava_subscribers.SYNC_REQUESTED_SUBSCRIBER_ID)

        handler(self._event(user, job.id))

        assert states.get(user.id, GEAR).status == Status.SUCCEEDED
        assert _gear_names(user.id) == {"Road bike"}

    def test_a_failure_before_the_last_attempt_keeps_the_claim_for_the_retry_and_the_last_one_frees_it(
        self, user, strava, states
    ):
        strava.on("GET", "/athlete", strava_factories.refused(500))
        job = states.begin(user.id, GEAR, conflict="busy")
        handler = jobs_registry.registry.get(strava_subscribers.SYNC_REQUESTED_SUBSCRIBER_ID)

        with pytest.raises(core_exceptions.DependencyFailedError):
            handler(self._event(user, job.id, retry_count=1))
        assert states.get(user.id, GEAR).status == Status.QUEUED
        with pytest.raises(core_exceptions.DependencyFailedError):
            handler(self._event(user, job.id, retry_count=3))

        assert states.get(user.id, GEAR).status == Status.FAILED

    def test_a_sync_the_runner_gave_up_on_is_closed_by_the_dead_letter_hook(self, user, states):
        job = states.begin(user.id, GEAR, conflict="busy")
        on_dead_letter = jobs_registry.registry.dead_letter_callback(strava_subscribers.SYNC_REQUESTED_SUBSCRIBER_ID)

        on_dead_letter(self._event(user, job.id), "lease expired")

        assert states.get(user.id, GEAR).status == Status.FAILED
        states.begin(user.id, GEAR, conflict="busy")

    def test_the_module_registers_its_handler_with_the_composition_root(self):
        registry = JobHandlerRegistry()

        strava_subscriber_registry.register_durable_handlers(registry)

        assert registry.subscribers_for(strava_events.STRAVA_SYNC_REQUESTED) == (
            strava_subscribers.SYNC_REQUESTED_SUBSCRIBER_ID,
        )


def test_the_link_and_sync_pools_stop_and_start_again_for_a_later_job(link_pool, sync_pool):
    strava_integration.shutdown_pools()
    ran = threading.Event()

    sync_pool.submit(ran.set)
    sync_pool.drain()

    assert ran.is_set()


class TestRequestedWithoutDurableJobs:
    def test_a_gear_sync_runs_on_the_in_process_pool_and_its_job_reports_the_outcome(
        self, committed_sessions, sign_in, user, strava, sync_pool
    ):
        _arrange_one_bike(strava)
        client = sign_in(user).client

        response = client.post(f"{_API}/strava/gear")
        sync_pool.drain()

        assert response.status_code == 202, response.text
        assert _gear_names(user.id) == {"Road bike"}
        job = client.get(response.headers["Content-Location"])
        assert (job.status_code, job.json()["status"]) == (200, "succeeded")

    def test_an_unlink_runs_on_the_pool_and_is_audited_once_the_pool_took_it(
        self, committed_sessions, sign_in, user, strava, sync_pool
    ):
        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))
        client = sign_in(user).client

        response = client.post(f"{_API}/strava/unlink", json=_STEP_UP)
        sync_pool.drain()

        assert response.status_code == 202, response.text
        with committed_sessions() as db:
            stored = strava_crud.require_strava_integration(user.id, db)
        assert stored.access_token is None
        (row,) = _audit(committed_sessions, _UNLINK_AUDIT)
        assert (row.outcome, row.target_owner_id) == ("success", str(user.id))

    def test_an_unlink_whose_step_up_is_refused_queues_and_audits_nothing(
        self, committed_sessions, sign_in, user, strava, sync_pool
    ):
        _arrange_one_bike(strava)
        client = sign_in(user).client

        refused = client.post(f"{_API}/strava/unlink", json={"step_up": {"current_password": "wrong"}})
        queued_after = client.post(f"{_API}/strava/gear")
        sync_pool.drain()

        assert refused.status_code in (401, 403), refused.text
        assert _audit(committed_sessions, _UNLINK_AUDIT) == []
        assert queued_after.status_code == 202

    def test_a_full_pool_refuses_the_unlink_without_auditing_it_and_frees_the_user_to_retry(
        self, committed_sessions, sign_in, user, strava, sync_pool
    ):
        release = threading.Event()
        for _ in range(core_attempt_capacity()):
            sync_pool.submit(release.wait)
        client = sign_in(user).client
        try:
            full = client.post(f"{_API}/strava/unlink", json=_STEP_UP)
        finally:
            release.set()
            sync_pool.drain()

        assert full.status_code == 503, full.text
        assert _audit(committed_sessions, _UNLINK_AUDIT) == []
        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))
        assert client.post(f"{_API}/strava/unlink", json=_STEP_UP).status_code == 202
        sync_pool.drain()


def core_attempt_capacity() -> int:
    """How many jobs fill the in-process sync pool."""
    import core.sync_runner as core_sync_runner

    return core_sync_runner.MAX_PENDING_LOCAL_SYNCS


class TestRunSync:
    @pytest.fixture
    def job(self, states, user):
        return states.begin(user.id, GEAR, conflict="busy")

    def test_a_gear_sync_runs_and_completes(self, user, job, strava, states, rate_limits):
        _arrange_one_bike(strava)

        strava_sync_service.run_sync(_payload(user, job.id), states, rate_limits)

        assert states.get(user.id, GEAR).status == Status.SUCCEEDED
        assert _gear_names(user.id) == {"Road bike"}

    def test_a_gear_sync_for_an_account_that_is_not_linked_is_recorded_as_failed(self, states, rate_limits, db):
        unlinked = make_user(db)
        job = states.begin(unlinked.id, GEAR, conflict="busy")

        strava_sync_service.run_sync(_payload(unlinked, job.id), states, rate_limits)

        assert states.get(unlinked.id, GEAR).status == Status.FAILED

    def test_a_rate_limit_defers_the_gear_sync_with_its_claim_held_and_does_not_raise(
        self, user, job, strava, states, rate_limits
    ):
        strava.on("GET", "/athlete", strava_factories.rate_limited())

        assert strava_sync_service.run_sync(_payload(user, job.id), states, rate_limits, will_retry=True) is None

        state = states.get(user.id, GEAR)
        assert (state.status, state.deferrals_without_progress) == (Status.QUEUED, 1)
        assert state.retry_at == rate_limits.rate_limited_until(strava_factories.CLIENT_ID)
        assert states.list_deferred(GEAR) == [(user.id, job.id, state.retry_at)]
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            states.begin(user.id, GEAR, conflict="busy")

    def test_a_rate_limited_token_refresh_defers_the_unlink_and_leaves_the_account_linked(
        self, expired_user, strava, states, rate_limits, committed_sessions
    ):
        strava.on("POST", "/oauth/token", strava_factories.rate_limited())
        job = states.begin(expired_user.id, UNLINK, conflict="busy")

        assert strava_sync_service.run_sync(_payload(expired_user, job.id, UNLINK), states, rate_limits) is None

        state = states.get(expired_user.id, UNLINK)
        assert state.status == Status.QUEUED
        assert state.retry_at == rate_limits.rate_limited_until(strava_factories.CLIENT_ID)
        assert states.list_deferred(UNLINK) == [(expired_user.id, job.id, state.retry_at)]
        with committed_sessions() as db:
            assert strava_crud.require_strava_integration(expired_user.id, db).access_token is not None

    def test_a_daily_limit_keeps_the_waiting_sync_past_its_usual_lifetime(
        self, user, strava, states, rate_limits, advance_state_clock
    ):
        strava.on("GET", "/athlete", strava_factories.rate_limited(daily=True))
        job = states.begin(user.id, GEAR, conflict="busy")

        strava_sync_service.run_sync(_payload(user, job.id), states, rate_limits)
        advance_state_clock(core_attempt_state.SYNC_TTL_SECONDS + 1)

        assert states.get(user.id, GEAR).status == Status.QUEUED
        assert len(states.list_deferred(GEAR)) == 1
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            states.begin(user.id, GEAR, conflict="busy")

    def test_a_sync_deferred_too_often_without_progress_fails_and_frees_its_claim(self, user, states, rate_limits):
        until = rate_limits.mark_rate_limited(strava_factories.CLIENT_ID)
        job = states.begin(user.id, GEAR, conflict="busy")
        for _ in range(core_sync_runner.MAX_DEFERRALS_WITHOUT_PROGRESS):
            states.defer(user.id, GEAR, job_id=job.id, retry_at=until, now=platform_clock().now())
            states.set_status(user.id, GEAR, Status.QUEUED, job_id=job.id)

        strava_sync_service.run_sync(_payload(user, job.id), states, rate_limits)

        state = states.get(user.id, GEAR)
        assert (state.status, state.error_code) == (Status.FAILED, core_sync_runner.RATE_LIMITED_ERROR_CODE)
        states.begin(user.id, GEAR, conflict="busy")

    def test_a_failure_a_worker_will_retry_keeps_the_claim_held(self, user, job, strava, states, rate_limits):
        strava.on("GET", "/athlete", strava_factories.refused(500))

        with pytest.raises(core_exceptions.DependencyFailedError):
            strava_sync_service.run_sync(_payload(user, job.id), states, rate_limits, will_retry=True)

        assert states.get(user.id, GEAR).status == Status.QUEUED
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            states.begin(user.id, GEAR, conflict="busy")

    def test_a_last_failure_is_recorded_and_frees_the_claim(self, user, job, strava, states, rate_limits):
        strava.on("GET", "/athlete", strava_factories.refused(500))

        with pytest.raises(core_exceptions.DependencyFailedError):
            strava_sync_service.run_sync(_payload(user, job.id), states, rate_limits, will_retry=False)

        assert states.get(user.id, GEAR).status == Status.FAILED
        states.begin(user.id, GEAR, conflict="busy")

    def test_a_sync_whose_state_expired_still_runs(self, user, strava, states, rate_limits):
        _arrange_one_bike(strava)

        strava_sync_service.run_sync(_payload(user, uuid.uuid4()), states, rate_limits)

        assert states.get(user.id, GEAR) is None
        assert _gear_names(user.id) == {"Road bike"}

    def test_an_unlink_whose_state_expired_still_unlinks(self, user, strava, states, rate_limits, committed_sessions):
        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))

        strava_sync_service.run_sync(_payload(user, uuid.uuid4(), UNLINK), states, rate_limits)

        with committed_sessions() as db:
            assert strava_crud.require_strava_integration(user.id, db).access_token is None

    def test_an_unlink_runs_and_completes_even_when_strava_was_not_linked(self, states, rate_limits, db):
        unlinked = make_user(db)
        job = states.begin(unlinked.id, UNLINK, conflict="busy")

        strava_sync_service.run_sync(_payload(unlinked, job.id, UNLINK), states, rate_limits)

        assert states.get(unlinked.id, UNLINK).status == Status.SUCCEEDED

    def test_a_link_is_never_run_as_a_sync_job_and_leaves_the_link_state_alone(self, user, states, rate_limits):
        job = states.begin(user.id, strava_constants.SyncKind.LINK, conflict="busy")

        with pytest.raises(ValueError, match="link"):
            strava_sync_service.run_sync(_payload(user, job.id, strava_constants.SyncKind.LINK), states, rate_limits)

        assert states.get(user.id, strava_constants.SyncKind.LINK).status == Status.QUEUED


class TestDeadLetter:
    def test_a_pending_sync_is_closed_so_the_user_can_queue_another(self, user, states):
        job = states.begin(user.id, GEAR, conflict="busy")

        strava_sync_service.close_dead_lettered_sync(_payload(user, job.id), states)

        assert states.get(user.id, GEAR).status == Status.FAILED
        states.begin(user.id, GEAR, conflict="busy")

    def test_a_finished_sync_is_left_as_it_is(self, user, states):
        job = states.begin(user.id, GEAR, conflict="busy")
        states.set_status(user.id, GEAR, Status.SUCCEEDED, job_id=job.id)

        strava_sync_service.close_dead_lettered_sync(_payload(user, job.id), states)

        assert states.get(user.id, GEAR).status == Status.SUCCEEDED

    def test_a_sync_a_newer_one_superseded_is_left_alone(self, user, states):
        old = states.begin(user.id, GEAR, conflict="busy")
        states.set_status(user.id, GEAR, Status.FAILED, job_id=old.id)
        states.begin(user.id, GEAR, conflict="busy")

        strava_sync_service.close_dead_lettered_sync(_payload(user, old.id), states)

        assert states.get(user.id, GEAR).status == Status.QUEUED

    def test_a_sync_whose_state_expired_is_left_alone(self, user, states, advance_state_clock):
        job = states.begin(user.id, GEAR, conflict="busy")
        advance_state_clock(core_attempt_state.SYNC_TTL_SECONDS + 1)

        strava_sync_service.close_dead_lettered_sync(_payload(user, job.id), states)

        assert states.get(user.id, GEAR) is None


class TestReadSyncJob:
    def test_the_current_job_reads_with_its_id_and_kind(self, user, states):
        job = states.begin(user.id, GEAR, conflict="busy")

        status = strava_integration.read_sync_job(job, platform_runtime.get_state())

        assert (status.id, status.kind, status.status) == (job.id, "strava_gear", Status.QUEUED)
        assert (status.retry_after, status.error_code) == (None, None)

    def test_a_deferred_sync_reads_with_when_it_runs_again(self, user, states):
        job = states.begin(user.id, GEAR, conflict="busy")
        retry_at = platform_clock().now() + timedelta(minutes=15)
        states.defer(user.id, GEAR, job_id=job.id, retry_at=retry_at, now=platform_clock().now())

        status = strava_integration.read_sync_job(job, platform_runtime.get_state())

        assert (status.status, status.retry_after) == (Status.QUEUED, retry_at)

    def test_a_sync_given_up_on_a_rate_limit_reads_with_its_reason(self, user, states):
        job = states.begin(user.id, GEAR, conflict="busy")
        states.set_status(user.id, GEAR, Status.FAILED, job_id=job.id, error_code="too_many_requests")

        status = strava_integration.read_sync_job(job, platform_runtime.get_state())

        assert (status.status, status.error_code, status.retry_after) == (Status.FAILED, "too_many_requests", None)

    def test_a_finished_job_reads_with_its_outcome(self, user, states):
        job = states.begin(user.id, GEAR, conflict="busy")
        states.set_status(user.id, GEAR, Status.SUCCEEDED, job_id=job.id)

        assert strava_integration.read_sync_job(job, platform_runtime.get_state()).status == Status.SUCCEEDED

    def test_a_job_replaced_by_a_later_sync_of_its_kind_reads_as_none(self, user, states):
        old = states.begin(user.id, GEAR, conflict="busy")
        states.set_status(user.id, GEAR, Status.SUCCEEDED, job_id=old.id)
        states.begin(user.id, GEAR, conflict="busy")

        assert strava_integration.read_sync_job(old, platform_runtime.get_state()) is None

    def test_an_expired_job_reads_as_none(self, user, states, advance_state_clock):
        job = states.begin(user.id, GEAR, conflict="busy")
        advance_state_clock(core_attempt_state.SYNC_TTL_SECONDS + 1)

        assert strava_integration.read_sync_job(job, platform_runtime.get_state()) is None


class TestRedispatch:
    @staticmethod
    def _deferred(states, user, kind=GEAR, *, due_in=timedelta(seconds=-1)):
        job = states.begin(user.id, kind, conflict="busy")
        retry_at = platform_clock().now() + due_in
        states.defer(user.id, kind, job_id=job.id, retry_at=retry_at, now=platform_clock().now())
        return job, retry_at

    def test_a_sync_not_yet_due_is_left_waiting(self, user, states, rate_limits, durable_jobs, committed_sessions):
        job, retry_at = self._deferred(states, user, due_in=timedelta(minutes=10))

        assert strava_sync_service.redispatch_deferred_syncs(states, rate_limits, platform_clock()) == 0

        assert _queued_events(committed_sessions) == []
        assert states.list_deferred(GEAR) == [(user.id, job.id, retry_at)]

    def test_a_due_gear_sync_and_a_due_unlink_are_published_once_for_a_worker(
        self, user, states, rate_limits, durable_jobs, committed_sessions
    ):
        jobs = {kind: self._deferred(states, user, kind)[0] for kind in (GEAR, UNLINK)}

        first = strava_sync_service.redispatch_deferred_syncs(states, rate_limits, platform_clock())
        second = strava_sync_service.redispatch_deferred_syncs(states, rate_limits, platform_clock())

        assert (first, second) == (2, 0)
        events = _queued_events(committed_sessions)
        assert sorted(event["kind"] for event in events) == ["gear", "unlink"]
        for event in events:
            kind = strava_constants.SyncKind(event["kind"])
            assert event == {"user_id": str(user.id), "job_id": str(jobs[kind].id), "kind": event["kind"]}
        assert set(_queued_sources(committed_sessions)) == {strava_constants.SYNC_SOURCE_SCHEDULER}
        for kind in (GEAR, UNLINK):
            state = states.get(user.id, kind)
            assert (state.status, state.retry_at) == (Status.QUEUED, None)
            assert states.list_deferred(kind) == []

    def test_without_durable_jobs_a_due_gear_sync_runs_on_the_pool(self, user, strava, states, rate_limits, sync_pool):
        _arrange_one_bike(strava)
        self._deferred(states, user)

        assert strava_sync_service.redispatch_deferred_syncs(states, rate_limits, platform_clock()) == 1
        sync_pool.drain()

        assert states.get(user.id, GEAR).status == Status.SUCCEEDED
        assert _gear_names(user.id) == {"Road bike"}

    def test_a_full_pool_keeps_the_sync_waiting_without_counting_it(self, user, states, rate_limits, monkeypatch):
        monkeypatch.setattr(strava_sync_service, "_sync_pool", _FullPool())
        job, retry_at = self._deferred(states, user)

        assert strava_sync_service.redispatch_deferred_syncs(states, rate_limits, platform_clock()) == 0

        state = states.get(user.id, GEAR)
        assert (state.retry_at, state.deferrals_without_progress) == (retry_at, 1)
        assert states.list_deferred(GEAR) == [(user.id, job.id, retry_at)]

    def test_a_failed_publish_keeps_the_sync_waiting(self, user, states, rate_limits, durable_jobs, monkeypatch):
        def refuse(*_args, **_kwargs):
            raise OperationalError("INSERT", {}, Exception("database down"))

        monkeypatch.setattr(strava_event_publishers, "publish_sync_requested", refuse)
        job, retry_at = self._deferred(states, user)

        assert strava_sync_service.redispatch_deferred_syncs(states, rate_limits, platform_clock()) == 0

        assert states.get(user.id, GEAR).retry_at == retry_at
        assert states.list_deferred(GEAR) == [(user.id, job.id, retry_at)]


class TestActivityRange:
    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """The range job is staged for a worker, so it does not run on a thread while the test reads it."""

    def _today(self):
        import core.timezone as core_timezone

        return core_timezone.today_in(core_timezone.or_default(None))

    def test_a_range_is_queued_as_a_job_of_whole_days(self, sign_in, user, committed_sessions):
        today = self._today()
        start, end = today - timedelta(days=3), today - timedelta(days=1)

        response = sign_in(user).client.post(
            f"{_API}/strava/activities", params={"start_date": start.isoformat(), "end_date": end.isoformat()}
        )

        assert response.status_code == 202, response.text
        body = response.json()
        assert (body["kind"], body["provider"]) == ("activity_refresh", "strava")
        with committed_sessions() as db:
            row = db.get(activity_ingestion_models.ActivityIngestionJob, uuid.UUID(body["id"]))
        assert (row.window_start.date(), row.window_start.hour) == (start, 0)
        assert (row.window_end.date(), row.window_end.hour, row.window_end.minute) == (end, 23, 59)
        assert response.headers["Content-Location"].endswith(body["id"])

    def test_a_second_open_range_is_a_conflict_naming_the_first_and_another_provider_is_not_blocked(
        self, sign_in, user, committed_sessions
    ):
        today = self._today()
        params = {
            "start_date": (today - timedelta(days=3)).isoformat(),
            "end_date": (today - timedelta(days=1)).isoformat(),
        }
        client = sign_in(user).client
        first = client.post(f"{_API}/strava/activities", params=params)
        with committed_sessions() as db:
            stage_job(
                db,
                user.id,
                kind=activity_ingestion_constants.IngestionJobKind.REFRESH,
                provider="garmin",
                window_start=datetime.now(UTC) - timedelta(days=3),
                window_end=datetime.now(UTC),
            )
            db.commit()

        second = client.post(f"{_API}/strava/activities", params=params)

        assert (first.status_code, second.status_code) == (202, 409), second.text
        assert second.headers["Content-Location"] == first.headers["Content-Location"]
        assert second.json()["job_id"] == first.json()["id"]

    def test_a_range_ending_in_the_future_is_refused(self, sign_in, user):
        end = self._today() + timedelta(days=1)

        response = sign_in(user).client.post(
            f"{_API}/strava/activities", params={"start_date": self._today().isoformat(), "end_date": end.isoformat()}
        )

        assert response.status_code == 400, response.text

    def test_a_reversed_range_is_refused(self, sign_in, user):
        today = self._today()

        response = sign_in(user).client.post(
            f"{_API}/strava/activities",
            params={"start_date": today.isoformat(), "end_date": (today - timedelta(days=2)).isoformat()},
        )

        assert response.status_code == 422, response.text

    def test_a_range_before_the_floor_date_is_refused_and_one_from_the_floor_date_is_queued(self, sign_in, user):
        import core.sync_runner as core_sync_runner

        last = self._today() - timedelta(days=1)
        floor = core_sync_runner.EARLIEST_SYNC_DATE
        client = sign_in(user).client

        before_the_floor = client.post(
            f"{_API}/strava/activities",
            params={"start_date": (floor - timedelta(days=1)).isoformat(), "end_date": last.isoformat()},
        )
        from_the_floor = client.post(
            f"{_API}/strava/activities", params={"start_date": floor.isoformat(), "end_date": last.isoformat()}
        )

        assert (before_the_floor.status_code, from_the_floor.status_code) == (400, 202)

    def test_a_multi_year_range_is_queued(self, sign_in, user):
        last = self._today() - timedelta(days=1)

        response = sign_in(user).client.post(
            f"{_API}/strava/activities",
            params={"start_date": (last - timedelta(days=5 * 366)).isoformat(), "end_date": last.isoformat()},
        )

        assert response.status_code == 202, response.text
