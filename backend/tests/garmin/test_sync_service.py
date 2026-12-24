"""Queueing and running Garmin Connect gear and health syncs, on the real database and platform state."""

import threading
import uuid
from datetime import date, timedelta

import garminconnect
import jasil.runtime as jasil_runtime
import pytest
from jasil.events import Event
from jasil.jobs import ContinueJob
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import StateBackendUnavailableError
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

import core.attempt_state as core_attempt_state
import core.config as core_config
import core.database as core_database
import core.exceptions as core_exceptions
import core.local_pool as core_local_pool
import core.sync_runner as core_sync_runner
import core.timezone as core_timezone
import modules.activities.activity_ingestion.models as ingestion_models
import modules.garmin.constants as garmin_constants
import modules.garmin.event_publishers as garmin_event_publishers
import modules.garmin.events as garmin_events
import modules.garmin.integration_service as garmin_integration
import modules.garmin.subscribers as garmin_subscribers
import modules.garmin.sync_service as garmin_sync_service
import modules.gears.gear.models as gear_models
import modules.health.health_steps.models as steps_models
import modules.notifications.constants as notifications_constants
import modules.notifications.integration_service as notifications_integration
from tests._factories import garmin as garmin_factories
from tests._factories.users import limit_account
from tests._helpers.clock import platform_clock
from tests._helpers.pools import DrainedPool
from tests.garmin.conftest import notifications_of, stored_token

Kind = garmin_constants.SyncKind
Status = garmin_constants.SyncStatus


def _today() -> date:
    """The day the tests' users (UTC) are in, read from the platform clock as the code reads it."""
    return core_timezone.today_in(core_timezone.or_default("UTC"))


@pytest.fixture
def durable(monkeypatch) -> list[Event]:
    """Switch durable jobs on and collect the ``garmin.sync_requested`` events published for a worker."""
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    events: list[Event] = []
    jasil_runtime.get_active_platform().events.subscribe(garmin_events.GARMIN_SYNC_REQUESTED, events.append)
    return events


def _gear_job(sync_states, user, **payload) -> garmin_events.SyncRequestedPayload:
    job = sync_states.begin(user.id, Kind.GEAR, conflict="busy")
    return garmin_events.SyncRequestedPayload(user_id=user.id, job_id=job.id, kind=Kind.GEAR, **payload)


def _health_job(sync_states, user, start: date, end: date) -> garmin_events.SyncRequestedPayload:
    job = sync_states.begin(user.id, Kind.HEALTH, conflict="busy", start_date=start, end_date=end)
    return garmin_events.SyncRequestedPayload(
        user_id=user.id, job_id=job.id, kind=Kind.HEALTH, start_date=start, end_date=end
    )


def _recent_job(sync_states, user) -> garmin_events.SyncRequestedPayload:
    job = sync_states.begin(user.id, Kind.HEALTH_RECENT, conflict="busy")
    return garmin_events.SyncRequestedPayload(
        user_id=user.id, job_id=job.id, kind=Kind.HEALTH_RECENT, start_date=_today(), end_date=_today()
    )


def _request_gear(sessions, user, sync_states, rate_limits):
    with sessions() as db:
        return garmin_sync_service.request_gear_sync(user.id, sync_states, rate_limits, db)


def _request_health(sessions, user, start: date, end: date, sync_states, rate_limits):
    with sessions() as db:
        return garmin_sync_service.request_health_sync(user.id, start, end, sync_states, rate_limits, db)


class TestGearOfAKeyLinkedAccount:
    def test_a_gear_sync_is_refused_and_nothing_is_queued(
        self, key_linked, sync_states, rate_limits, committed_sessions, sync_pool
    ):
        with pytest.raises(core_exceptions.ConflictError, match="personal API key"):
            _request_gear(committed_sessions, key_linked, sync_states, rate_limits)

        assert sync_states.get(key_linked.id, garmin_constants.SyncKind.GEAR) is None


class TestRequestWithoutDurableJobs:
    def test_a_gear_sync_is_queued_runs_on_the_pool_and_records_its_outcome(
        self, account, linked, sync_states, rate_limits, committed_sessions, sync_pool, hints
    ):
        account.gear = [garmin_factories.gear_payload("g-1")]
        running, release = threading.Event(), threading.Event()

        def hold_the_sync(method):
            if method == "get_device_last_used":
                running.set()
                release.wait(10)

        account.on_call = hold_the_sync

        queued = _request_gear(committed_sessions, linked, sync_states, rate_limits)

        assert running.wait(10)
        assert (queued.kind, queued.status) == ("garmin_sync_gear", Status.QUEUED)
        assert sync_states.get(linked.id, Kind.GEAR).status == Status.RUNNING
        release.set()
        sync_pool.shutdown(wait=True)
        assert sync_states.get(linked.id, Kind.GEAR).status == Status.SUCCEEDED
        with committed_sessions() as db:
            assert db.scalars(select(gear_models.Gear.garminconnect_gear_id)).all().count("g-1") == 1
        assert "GEARS_CHANGED" in [hint.get("message") for _, hint in hints]

    def test_a_sync_waiting_for_a_worker_is_recorded_queued(
        self, linked, sync_states, rate_limits, committed_sessions, blocked_pool, monkeypatch
    ):
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", blocked_pool.with_held_worker(3))

        _request_gear(committed_sessions, linked, sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.GEAR).status == Status.QUEUED

    def test_a_second_sync_of_a_kind_while_one_is_pending_is_a_conflict(
        self, linked, sync_states, rate_limits, committed_sessions, blocked_pool, monkeypatch
    ):
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", blocked_pool.with_held_worker(5))
        _request_gear(committed_sessions, linked, sync_states, rate_limits)

        with pytest.raises(core_exceptions.ConflictError):
            _request_gear(committed_sessions, linked, sync_states, rate_limits)

    def test_other_kinds_and_other_users_are_not_blocked(
        self, linked, make_linked, sync_states, rate_limits, committed_sessions, blocked_pool, monkeypatch
    ):
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", blocked_pool.with_held_worker(6))
        other = make_linked()
        _request_gear(committed_sessions, linked, sync_states, rate_limits)

        _request_health(committed_sessions, linked, _today(), _today(), sync_states, rate_limits)
        _request_gear(committed_sessions, other, sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.HEALTH).status == Status.QUEUED
        assert sync_states.get(other.id, Kind.GEAR).status == Status.QUEUED

    def test_a_sync_that_cannot_be_queued_does_not_block_a_retry(
        self, linked, sync_states, rate_limits, committed_sessions, closed_pool, sync_pool, monkeypatch
    ):
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", closed_pool)
        with pytest.raises(RuntimeError):
            _request_gear(committed_sessions, linked, sync_states, rate_limits)
        assert sync_states.get(linked.id, Kind.GEAR).status == Status.FAILED
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", sync_pool)

        _request_gear(committed_sessions, linked, sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.GEAR).status in {Status.QUEUED, Status.RUNNING, Status.FAILED}

    def test_the_pool_refuses_syncs_beyond_its_limit_and_the_sync_is_recorded_failed(
        self, linked, sync_states, rate_limits, committed_sessions, blocked_pool, monkeypatch
    ):
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", blocked_pool.with_held_worker(1))

        with pytest.raises(core_exceptions.ServiceUnavailableError):
            _request_gear(committed_sessions, linked, sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.GEAR).status == Status.FAILED


class TestRequestWithDurableJobs:
    def test_a_health_sync_is_published_for_a_worker_and_not_run_here(
        self, account, linked, sync_states, rate_limits, committed_sessions, durable
    ):
        today = _today()

        result = _request_health(committed_sessions, linked, today - timedelta(days=2), today, sync_states, rate_limits)

        [event] = durable
        assert event.source == garmin_constants.SYNC_SOURCE_API
        assert event.payload == {
            "user_id": str(linked.id),
            "job_id": str(result.id),
            "kind": "health",
            "start_date": (today - timedelta(days=2)).isoformat(),
            "end_date": today.isoformat(),
            "activity_id": None,
        }
        assert result.status == Status.QUEUED
        state = sync_states.get(linked.id, Kind.HEALTH)
        assert (state.status, state.start_date, state.end_date) == (Status.QUEUED, today - timedelta(days=2), today)
        assert account.calls == []

    def test_a_second_sync_of_a_kind_while_one_is_pending_is_a_conflict_and_publishes_nothing_more(
        self, linked, sync_states, rate_limits, committed_sessions, durable
    ):
        _request_gear(committed_sessions, linked, sync_states, rate_limits)

        with pytest.raises(core_exceptions.ConflictError):
            _request_gear(committed_sessions, linked, sync_states, rate_limits)

        assert len(durable) == 1


class TestRequestRanges:
    def test_a_health_range_starting_before_the_floor_date_is_refused_and_nothing_is_queued(
        self, linked, sync_states, rate_limits, committed_sessions, durable
    ):
        before_the_floor = core_sync_runner.EARLIEST_SYNC_DATE - timedelta(days=1)

        with pytest.raises(core_exceptions.InvalidInputError, match="2000-01-01"):
            _request_health(committed_sessions, linked, before_the_floor, _today(), sync_states, rate_limits)

        assert durable == []
        assert sync_states.get(linked.id, Kind.HEALTH) is None

    def test_a_health_range_starting_on_the_floor_date_is_accepted(
        self, linked, sync_states, rate_limits, committed_sessions, durable
    ):
        _request_health(
            committed_sessions, linked, core_sync_runner.EARLIEST_SYNC_DATE, _today(), sync_states, rate_limits
        )

        assert len(durable) == 1

    def test_a_multi_year_health_range_is_accepted(self, linked, sync_states, rate_limits, committed_sessions, durable):
        today = _today()

        _request_health(committed_sessions, linked, today - timedelta(days=5 * 366), today, sync_states, rate_limits)

        assert len(durable) == 1

    @pytest.mark.parametrize(("detail_days", "reach"), [(0, core_sync_runner.LIMITED_SYNC_DAYS), (7, 7), (90, 90)])
    def test_a_health_range_of_an_account_that_may_not_import_in_bulk_reaches_only_its_health_days(
        self, linked, sync_states, rate_limits, committed_sessions, durable, detail_days, reach
    ):
        # The limit of the activity detail is another one, and does not move the first day.
        limit_account(
            committed_sessions,
            linked.id,
            bulk_import_allowed=False,
            health_detail_days=detail_days,
            activity_detail_days=45,
        )
        first = _today() - timedelta(days=reach)

        with pytest.raises(core_exceptions.InvalidInputError, match=first.isoformat()):
            _request_health(committed_sessions, linked, first - timedelta(days=1), _today(), sync_states, rate_limits)
        assert durable == []

        _request_health(committed_sessions, linked, first, _today(), sync_states, rate_limits)
        assert len(durable) == 1

    def test_a_range_ending_after_the_users_today_is_refused(
        self, linked, sync_states, rate_limits, committed_sessions, durable
    ):
        tomorrow = _today() + timedelta(days=1)

        with pytest.raises(core_exceptions.InvalidInputError, match="future"):
            _request_health(committed_sessions, linked, _today(), tomorrow, sync_states, rate_limits)

        assert durable == []

    def test_an_activities_range_starting_before_the_floor_date_is_refused_and_no_job_is_created(
        self, linked, committed_sessions
    ):
        with (
            committed_sessions() as db,
            pytest.raises(core_exceptions.InvalidInputError, match="must not be before 2000-01-01"),
        ):
            garmin_sync_service.request_activities_sync(
                linked.id, date(1999, 12, 31), _today(), jasil_runtime.get_active_platform().storage, db
            )

        with committed_sessions() as db:
            assert db.scalars(select(ingestion_models.ActivityIngestionJob)).all() == []

    def test_an_activities_range_ending_after_the_users_today_is_refused(self, linked, committed_sessions):
        with committed_sessions() as db, pytest.raises(core_exceptions.InvalidInputError, match="future"):
            garmin_sync_service.request_activities_sync(
                linked.id, _today(), _today() + timedelta(days=1), jasil_runtime.get_active_platform().storage, db
            )


class TestReadSyncJob:
    def test_a_job_reads_with_its_id_and_kind(self, unlinked, sync_states):
        job = sync_states.begin(unlinked.id, Kind.HEALTH, conflict="busy")

        read = garmin_integration.read_sync_job(job, jasil_runtime.get_state())

        assert (read.id, read.kind, read.status) == (job.id, "garmin_sync_health", Status.QUEUED)
        assert (read.retry_after, read.error_code) == (None, None)

    def test_a_health_range_sync_reads_with_its_dates(self, unlinked, sync_states):
        first, last = _today() - timedelta(days=3), _today()
        job = sync_states.begin(unlinked.id, Kind.HEALTH, conflict="busy", start_date=first, end_date=last)

        read = garmin_integration.read_sync_job(job, jasil_runtime.get_state())

        assert (read.start_date, read.end_date) == (first, last)

    def test_a_job_without_a_range_reads_without_dates(self, unlinked, sync_states):
        job = sync_states.begin(unlinked.id, Kind.GEAR, conflict="busy")

        read = garmin_integration.read_sync_job(job, jasil_runtime.get_state())

        assert (read.start_date, read.end_date) == (None, None)

    def test_a_deferred_sync_reads_with_when_it_runs_again(self, unlinked, sync_states):
        job = sync_states.begin(unlinked.id, Kind.HEALTH, conflict="busy")
        retry_at = platform_clock().now() + timedelta(minutes=15)
        sync_states.defer(unlinked.id, Kind.HEALTH, job_id=job.id, retry_at=retry_at, now=platform_clock().now())

        read = garmin_integration.read_sync_job(job, jasil_runtime.get_state())

        assert (read.status, read.retry_after) == (Status.QUEUED, retry_at)

    def test_a_sync_given_up_on_a_rate_limit_reads_with_its_reason(self, unlinked, sync_states):
        job = sync_states.begin(unlinked.id, Kind.HEALTH, conflict="busy")
        sync_states.set_status(unlinked.id, Kind.HEALTH, Status.FAILED, job_id=job.id, error_code="too_many_requests")

        read = garmin_integration.read_sync_job(job, jasil_runtime.get_state())

        assert (read.status, read.error_code, read.retry_after) == (Status.FAILED, "too_many_requests", None)

    def test_a_recent_pull_reads_as_its_own_kind(self, unlinked, sync_states):
        job = sync_states.begin(unlinked.id, Kind.HEALTH_RECENT, conflict="busy")

        assert garmin_integration.read_sync_job(job, jasil_runtime.get_state()).kind == "garmin_sync_health_recent"

    def test_an_earlier_job_reads_as_gone_once_the_next_one_started(self, unlinked, sync_states):
        first = sync_states.begin(unlinked.id, Kind.GEAR, conflict="busy")
        sync_states.set_status(unlinked.id, Kind.GEAR, Status.SUCCEEDED, job_id=first.id)
        second = sync_states.begin(unlinked.id, Kind.GEAR, conflict="busy")
        state = jasil_runtime.get_state()

        assert garmin_integration.read_sync_job(first, state) is None
        assert garmin_integration.read_sync_job(second, state).id == second.id

    def test_an_expired_job_reads_as_gone(self, unlinked, sync_states):
        job = sync_states.begin(unlinked.id, Kind.GEAR, conflict="busy")
        jasil_runtime.get_state().delete(core_attempt_state.key("garmin", "sync:state", job.subject))

        assert garmin_integration.read_sync_job(job, jasil_runtime.get_state()) is None


class TestRunSync:
    def test_a_gear_sync_stores_the_gear_and_a_health_sync_the_days_and_each_tells_the_browser_what_to_refetch(
        self, account, linked, make_linked, sync_states, rate_limits, committed_sessions, hints
    ):
        other = make_linked()
        account.gear = [garmin_factories.gear_payload("g-1")]
        account.daily_steps = [garmin_factories.steps_entry(_today().isoformat(), 4200)]
        gear = _gear_job(sync_states, linked)
        health = _health_job(sync_states, other, _today(), _today())

        garmin_sync_service.run_sync(gear, sync_states, rate_limits)
        garmin_sync_service.run_sync(health, sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.GEAR).status == Status.SUCCEEDED
        assert sync_states.get(other.id, Kind.HEALTH).status == Status.SUCCEEDED
        with committed_sessions() as db:
            assert db.scalars(
                select(steps_models.HealthSteps.steps).where(steps_models.HealthSteps.user_id == other.id)
            ).all() == [4200]
        messages = [
            (key, hint["message"], hint.get("kind"))
            for key, hint in hints
            if hint["message"] in {"JOB_STATUS_CHANGED", "GEARS_CHANGED", "HEALTH_CHANGED"}
        ]
        assert [(message, kind) for _, message, kind in messages if _.endswith(str(linked.id))] == [
            ("JOB_STATUS_CHANGED", "garmin_sync_gear"),
            ("GEARS_CHANGED", None),
        ]
        assert [(message, kind) for _, message, kind in messages if _.endswith(str(other.id))] == [
            ("JOB_STATUS_CHANGED", "garmin_sync_health"),
            ("HEALTH_CHANGED", None),
        ]

    def test_a_sync_that_did_not_run_is_failed_announces_its_job_but_not_a_refetch_and_releases_its_claim(
        self, account, unlinked, sync_states, rate_limits, hints
    ):
        job = _gear_job(sync_states, unlinked)

        garmin_sync_service.run_sync(job, sync_states, rate_limits)

        assert sync_states.get(unlinked.id, Kind.GEAR).status == Status.FAILED
        assert [hint["message"] for _, hint in hints] == ["JOB_STATUS_CHANGED"]
        sync_states.begin(unlinked.id, Kind.GEAR, conflict="busy")

    def test_a_failure_nothing_retries_is_recorded_released_and_raised(self, account, linked, sync_states, rate_limits):
        account.fail("get_device_last_used", RuntimeError("boom"))
        job = _gear_job(sync_states, linked)

        with pytest.raises(RuntimeError):
            garmin_sync_service.run_sync(job, sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.GEAR).status == Status.FAILED
        sync_states.begin(linked.id, Kind.GEAR, conflict="busy")

    def test_a_failure_with_attempts_left_stays_queued_and_claimed_for_its_retry(
        self, account, linked, sync_states, rate_limits
    ):
        account.fail("get_device_last_used", RuntimeError("boom"))
        job = _gear_job(sync_states, linked)

        with pytest.raises(RuntimeError):
            garmin_sync_service.run_sync(job, sync_states, rate_limits, will_retry=True)

        assert sync_states.get(linked.id, Kind.GEAR).status == Status.QUEUED
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            sync_states.begin(linked.id, Kind.GEAR, conflict="busy")

    def test_a_rate_limited_sync_is_failed_without_a_retry_and_records_the_limit_for_every_replica(
        self, account, linked, sync_states, rate_limits
    ):
        account.fail("get_device_last_used", garminconnect.GarminConnectTooManyRequestsError("429"))
        job = _gear_job(sync_states, linked)

        garmin_sync_service.run_sync(job, sync_states, rate_limits, will_retry=True)

        assert sync_states.get(linked.id, Kind.GEAR).status == Status.FAILED
        assert rate_limits.rate_limited_until(linked.id) is not None
        assert sync_states.list_deferred(Kind.GEAR) == []
        sync_states.begin(linked.id, Kind.GEAR, conflict="busy")

    def test_a_rate_limited_recent_pull_is_failed_not_deferred(self, account, linked, sync_states, rate_limits):
        account.fail("get_body_composition", garminconnect.GarminConnectTooManyRequestsError("429"))
        job = _recent_job(sync_states, linked)

        garmin_sync_service.run_sync(job, sync_states, rate_limits, will_retry=True)

        state = sync_states.get(linked.id, Kind.HEALTH_RECENT)
        assert (state.status, state.retry_at) == (Status.FAILED, None)
        assert sync_states.list_deferred(Kind.HEALTH_RECENT) == []

    def test_a_recent_pull_fetches_its_window_and_tells_the_browser(
        self, account, linked, sync_states, rate_limits, hints
    ):
        job = _recent_job(sync_states, linked)

        garmin_sync_service.run_sync(job, sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.HEALTH_RECENT).status == Status.SUCCEEDED
        assert account.called("get_daily_steps") == [((_today().isoformat(), _today().isoformat()),)]
        assert "HEALTH_CHANGED" in [hint["message"] for _, hint in hints]

    def test_a_sync_whose_state_expired_still_runs(self, account, linked, sync_states, rate_limits):
        job = garmin_events.SyncRequestedPayload(user_id=linked.id, job_id=uuid.uuid4(), kind=Kind.GEAR)

        garmin_sync_service.run_sync(job, sync_states, rate_limits)

        assert account.calls != []
        assert sync_states.get(linked.id, Kind.GEAR) is None

    def test_a_health_range_whose_state_expired_is_fetched_from_its_first_day_and_recorded(
        self, account, linked, sync_states, rate_limits
    ):
        job = garmin_events.SyncRequestedPayload(
            user_id=linked.id,
            job_id=uuid.uuid4(),
            kind=Kind.HEALTH,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 1),
        )

        assert garmin_sync_service.run_sync(job, sync_states, rate_limits) is core_sync_runner.SyncOutcome.SYNCED

        assert account.called("get_daily_steps") == [(("2026-01-01", "2026-01-01"),)]
        state = sync_states.get(linked.id, Kind.HEALTH, job_id=job.job_id)
        assert (state.status, state.start_date, state.end_date) == (Status.SUCCEEDED, job.start_date, job.end_date)
        sync_states.begin(linked.id, Kind.HEALTH, conflict="busy")

    def test_a_sync_refused_by_an_active_limit_is_failed_without_a_retry_or_a_call_to_garmin(
        self, account, linked, sync_states, rate_limits
    ):
        until = rate_limits.mark_rate_limited(linked.id)
        job = _gear_job(sync_states, linked)

        garmin_sync_service.run_sync(job, sync_states, rate_limits, will_retry=True)

        assert sync_states.get(linked.id, Kind.GEAR).status == Status.FAILED
        assert rate_limits.rate_limited_until(linked.id) == until
        assert account.clients == []

    def test_a_rejected_token_unlinks_the_account_and_the_sync_is_failed(
        self, account, linked, sync_states, rate_limits, committed_sessions
    ):
        account.fail("get_device_last_used", garminconnect.GarminConnectAuthenticationError("401"))
        job = _gear_job(sync_states, linked)

        garmin_sync_service.run_sync(job, sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.GEAR).status == Status.FAILED
        assert stored_token(committed_sessions, linked.id) is None

    def test_a_health_payload_needs_a_date_range(self, unlinked):
        with pytest.raises(ValueError):
            garmin_events.SyncRequestedPayload(user_id=unlinked.id, job_id=uuid.uuid4(), kind=Kind.HEALTH)


class TestDurableHandler:
    @staticmethod
    def _event(job: garmin_events.SyncRequestedPayload, retry_count: int, max_attempts: int | None = 3) -> Event:
        return Event(
            event_id="evt-1",
            event_type=garmin_events.GARMIN_SYNC_REQUESTED,
            source="test",
            timestamp="2026-10-31T00:00:00+00:00",
            payload=job.model_dump(mode="json"),
            retry_count=retry_count,
            max_attempts=max_attempts,
        )

    @staticmethod
    def _registry() -> JobHandlerRegistry:
        registry = JobHandlerRegistry()
        garmin_subscribers.register_durable_handlers(registry)
        return registry

    def test_the_handler_runs_the_sync_over_the_platform_state(self, account, linked, sync_states, committed_sessions):
        account.gear = [garmin_factories.gear_payload("g-1")]
        job = _gear_job(sync_states, linked)

        self._registry().get(garmin_subscribers.SYNC_REQUESTED_SUBSCRIBER_ID)(self._event(job, 1))

        assert sync_states.get(linked.id, Kind.GEAR).status == Status.SUCCEEDED
        with committed_sessions() as db:
            assert db.scalars(select(gear_models.Gear.garminconnect_gear_id)).all().count("g-1") == 1

    @pytest.mark.parametrize(("retry_count", "status"), [(1, Status.QUEUED), (2, Status.QUEUED), (3, Status.FAILED)])
    def test_a_failed_sync_is_asked_to_retry_only_while_attempts_remain(
        self, account, linked, sync_states, retry_count, status
    ):
        account.fail("get_device_last_used", RuntimeError("boom"))
        job = _gear_job(sync_states, linked)

        with pytest.raises(RuntimeError):
            self._registry().get(garmin_subscribers.SYNC_REQUESTED_SUBSCRIBER_ID)(self._event(job, retry_count))

        assert sync_states.get(linked.id, Kind.GEAR).status == status

    def test_the_handler_is_registered_with_the_dead_letter_callback(self):
        assert self._registry().dead_letter_subscriber_ids() == {garmin_subscribers.SYNC_REQUESTED_SUBSCRIBER_ID}


class TestDeadLetter:
    """A sync the runner gave up on ends as failed, however its last attempt ended."""

    @staticmethod
    def _dead_letter(job: garmin_events.SyncRequestedPayload, error: str | None) -> None:
        registry = JobHandlerRegistry()
        garmin_subscribers.register_durable_handlers(registry)
        event = TestDurableHandler._event(job, 3)
        registry.dead_letter_callback(garmin_subscribers.SYNC_REQUESTED_SUBSCRIBER_ID)(event, error)

    @pytest.mark.parametrize("status", [Status.QUEUED, Status.RUNNING])
    def test_a_pending_sync_is_failed_and_its_claim_released(self, linked, sync_states, status):
        job = _gear_job(sync_states, linked)
        sync_states.set_status(linked.id, Kind.GEAR, status, job_id=job.job_id)

        self._dead_letter(job, "lease expired")

        assert sync_states.get(linked.id, Kind.GEAR).status == Status.FAILED
        sync_states.begin(linked.id, Kind.GEAR, conflict="busy")

    def test_a_sync_that_already_finished_is_left_alone(self, linked, sync_states):
        job = _gear_job(sync_states, linked)
        sync_states.set_status(linked.id, Kind.GEAR, Status.SUCCEEDED, job_id=job.job_id)

        self._dead_letter(job, None)

        assert sync_states.get(linked.id, Kind.GEAR).status == Status.SUCCEEDED

    def test_an_expired_state_is_not_resurrected(self, linked, sync_states):
        job = garmin_events.SyncRequestedPayload(user_id=linked.id, job_id=uuid.uuid4(), kind=Kind.GEAR)

        self._dead_letter(job, None)

        assert sync_states.get(linked.id, Kind.GEAR) is None

    def test_a_sync_a_newer_one_superseded_is_left_alone(self, linked, sync_states):
        old = _gear_job(sync_states, linked)
        jasil_runtime.get_state().delete(
            core_attempt_state.key("garmin", "sync:claim", f"{linked.id}:{Kind.GEAR.value}")
        )
        newer = sync_states.begin(linked.id, Kind.GEAR, conflict="busy")

        garmin_sync_service.close_dead_lettered_sync(old, sync_states)

        assert sync_states.get(linked.id, Kind.GEAR, job_id=newer.id).status == Status.QUEUED
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            sync_states.begin(linked.id, Kind.GEAR, conflict="busy")


class _WaitProbePool(core_local_pool.BoundedPool):
    """A pool that records how many database connections are checked out when a submitter starts to wait."""

    def __init__(self) -> None:
        super().__init__("test-garmin-probe", workers=2, max_pending=10)
        self.checked_out: list[int] = []

    def submit_waiting(self, wait_seconds, run, /, *args, **kwargs):
        self.checked_out.append(core_database.engine.pool.checkedout())
        return super().submit_waiting(wait_seconds, run, *args, **kwargs)


class _FirstSubmitFails(core_local_pool.BoundedPool):
    """A pool that refuses its first job with a bug-like error and accepts the rest."""

    def __init__(self) -> None:
        super().__init__("test-garmin-flaky", workers=1, max_pending=10)
        self.refused = False

    def submit_waiting(self, wait_seconds, run, /, *args, **kwargs):
        if not self.refused:
            self.refused = True
            raise RuntimeError("cannot schedule")
        return super().submit_waiting(wait_seconds, run, *args, **kwargs)


class TestRecentHealth:
    def test_with_durable_jobs_each_linked_user_is_queued_for_a_worker_in_pages(
        self, linked, make_linked, unlinked, sync_states, rate_limits, durable, monkeypatch
    ):
        monkeypatch.setattr(garmin_sync_service, "_USERS_PAGE_SIZE", 2)
        users = [linked, make_linked(), make_linked()]

        garmin_sync_service.sync_recent_health(sync_states, rate_limits)

        assert sorted(event.payload["user_id"] for event in durable) == sorted(str(user.id) for user in users)
        assert str(unlinked.id) not in {event.payload["user_id"] for event in durable}

    def test_the_window_is_the_users_local_yesterday_and_today_and_the_scheduler_is_the_source(
        self, linked, sync_states, rate_limits, durable
    ):
        garmin_sync_service.sync_recent_health(sync_states, rate_limits)

        [event] = durable
        assert (event.payload["start_date"], event.payload["end_date"]) == (
            (_today() - timedelta(days=1)).isoformat(),
            _today().isoformat(),
        )
        assert event.source == garmin_constants.SYNC_SOURCE_SCHEDULER

    def test_a_user_with_a_pending_recent_pull_is_skipped(self, linked, make_linked, sync_states, rate_limits, durable):
        other = make_linked()
        sync_states.begin(linked.id, Kind.HEALTH_RECENT, conflict="busy")

        garmin_sync_service.sync_recent_health(sync_states, rate_limits)

        assert [event.payload["user_id"] for event in durable] == [str(other.id)]

    def test_a_running_range_sync_does_not_hold_back_the_recent_pull(self, linked, sync_states, rate_limits, durable):
        sync_states.begin(linked.id, Kind.HEALTH, conflict="busy", start_date=date(2020, 1, 1), end_date=_today())

        garmin_sync_service.sync_recent_health(sync_states, rate_limits)

        [event] = durable
        assert (event.payload["user_id"], event.payload["kind"]) == (str(linked.id), "health_recent")
        recent = sync_states.get(linked.id, Kind.HEALTH_RECENT)
        assert (recent.status, recent.start_date) == (Status.QUEUED, None)
        assert sync_states.get(linked.id, Kind.HEALTH).status == Status.QUEUED

    def test_without_durable_jobs_each_user_goes_to_the_pool_not_the_scheduler_thread(
        self, account, linked, make_linked, sync_states, rate_limits, blocked_pool, monkeypatch
    ):
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", blocked_pool.with_held_worker(5))
        users = [linked, make_linked()]

        garmin_sync_service.sync_recent_health(sync_states, rate_limits)

        assert [sync_states.get(user.id, Kind.HEALTH_RECENT).status for user in users] == [
            Status.QUEUED,
            Status.QUEUED,
        ]
        assert account.calls == []

    def test_no_connection_is_held_while_waiting_for_a_pool_slot(
        self, account, linked, sync_states, rate_limits, monkeypatch, committed_sessions
    ):
        pool = _WaitProbePool()
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", pool)

        try:
            garmin_sync_service.sync_recent_health(sync_states, rate_limits)
        finally:
            pool.shutdown(wait=True)

        assert pool.checked_out == [0]

    def test_a_pool_that_stays_full_ends_the_pass(
        self, linked, make_linked, sync_states, rate_limits, blocked_pool, monkeypatch
    ):
        monkeypatch.setattr(garmin_constants, "SCHEDULED_SLOT_WAIT_SECONDS", 0.01)
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", blocked_pool.with_held_worker(1))
        first, second = sorted([linked, make_linked()], key=lambda user: user.id)

        garmin_sync_service.sync_recent_health(sync_states, rate_limits)

        assert sync_states.get(first.id, Kind.HEALTH_RECENT).status == Status.FAILED
        assert sync_states.get(second.id, Kind.HEALTH_RECENT) is None

    def test_a_user_waits_for_a_slot_to_free_instead_of_being_skipped(
        self, account, linked, sync_states, rate_limits, blocked_pool, monkeypatch
    ):
        pool = blocked_pool.with_held_worker(1)
        monkeypatch.setattr(garmin_constants, "SCHEDULED_SLOT_WAIT_SECONDS", 10)
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", pool)
        threading.Timer(0.05, blocked_pool.release.set).start()

        garmin_sync_service.sync_recent_health(sync_states, rate_limits)
        pool.drain()

        assert sync_states.get(linked.id, Kind.HEALTH_RECENT).status == Status.SUCCEEDED

    def test_one_user_failing_does_not_stop_the_rest(
        self, account, linked, make_linked, sync_states, rate_limits, monkeypatch, caplog
    ):
        pool = _FirstSubmitFails()
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", pool)
        first, second = sorted([linked, make_linked()], key=lambda user: user.id)

        try:
            garmin_sync_service.sync_recent_health(sync_states, rate_limits)
        finally:
            pool.shutdown(wait=True)

        assert sync_states.get(first.id, Kind.HEALTH_RECENT).status == Status.FAILED
        assert sync_states.get(second.id, Kind.HEALTH_RECENT).status != Status.FAILED
        assert "Error syncing recent Garmin Connect health data for user" in caplog.text


def _day(offset: int) -> date:
    return date(2026, 1, 1) + timedelta(days=offset)


def _range_job(sync_states, user, days: int = 60) -> garmin_events.SyncRequestedPayload:
    return _health_job(sync_states, user, _day(0), _day(days - 1))


class TestHealthRangeDeferral:
    """A health range sync that meets Garmin Connect's rate limit waits for it, then resumes where it stopped."""

    def test_a_rate_limit_mid_range_defers_the_sync_with_its_cursor_and_does_not_raise(
        self, account, linked, sync_states, rate_limits, hints
    ):
        account.fail(
            "get_daily_steps",
            garminconnect.GarminConnectTooManyRequestsError("429"),
            key=(_day(28).isoformat(), _day(55).isoformat()),
        )
        job = _range_job(sync_states, linked)

        assert garmin_sync_service.run_sync(job, sync_states, rate_limits, will_retry=True) is None

        state = sync_states.get(linked.id, Kind.HEALTH)
        assert (state.status, state.cursor, state.deferrals_without_progress) == (Status.QUEUED, _day(28), 1)
        assert state.retry_at == rate_limits.rate_limited_until(linked.id)
        assert sync_states.list_deferred(Kind.HEALTH) == [(linked.id, job.job_id, state.retry_at)]
        assert "HEALTH_CHANGED" not in [hint["message"] for _, hint in hints]
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            sync_states.begin(linked.id, Kind.HEALTH, conflict="busy")

    def test_an_active_limit_defers_the_sync_before_any_call(self, account, linked, sync_states, rate_limits):
        until = rate_limits.mark_rate_limited(linked.id)
        job = _range_job(sync_states, linked)

        garmin_sync_service.run_sync(job, sync_states, rate_limits)

        state = sync_states.get(linked.id, Kind.HEALTH)
        assert (state.status, state.retry_at, state.cursor) == (Status.QUEUED, until, None)
        assert sync_states.list_deferred(Kind.HEALTH) == [(linked.id, job.job_id, until)]
        assert account.clients == []

    def test_a_sync_deferred_too_often_without_progress_fails_and_frees_its_claim(
        self, account, linked, sync_states, rate_limits
    ):
        until = rate_limits.mark_rate_limited(linked.id)
        job = _range_job(sync_states, linked)
        for _ in range(core_sync_runner.MAX_DEFERRALS_WITHOUT_PROGRESS):
            sync_states.defer(linked.id, Kind.HEALTH, job_id=job.job_id, retry_at=until, now=platform_clock().now())
            sync_states.set_status(linked.id, Kind.HEALTH, Status.QUEUED, job_id=job.job_id)

        garmin_sync_service.run_sync(job, sync_states, rate_limits)

        state = sync_states.get(linked.id, Kind.HEALTH)
        assert (state.status, state.error_code) == (Status.FAILED, "too_many_requests")
        sync_states.begin(linked.id, Kind.HEALTH, conflict="busy")

    def test_the_twelfth_deferral_without_progress_still_waits_and_the_next_limit_fails_the_sync(
        self, account, linked, sync_states, rate_limits
    ):
        until = rate_limits.mark_rate_limited(linked.id)
        job = _range_job(sync_states, linked)
        # Literals on purpose: they pin the give-up at twelve deferrals without progress.
        for _ in range(11):
            sync_states.defer(linked.id, Kind.HEALTH, job_id=job.job_id, retry_at=until, now=platform_clock().now())
            sync_states.set_status(linked.id, Kind.HEALTH, Status.QUEUED, job_id=job.job_id)

        garmin_sync_service.run_sync(job, sync_states, rate_limits)

        state = sync_states.get(linked.id, Kind.HEALTH)
        assert (state.status, state.deferrals_without_progress, state.error_code) == (Status.QUEUED, 12, None)

        garmin_sync_service.run_sync(job, sync_states, rate_limits)

        state = sync_states.get(linked.id, Kind.HEALTH)
        assert (state.status, state.error_code) == (Status.FAILED, "too_many_requests")
        assert account.clients == []

    def test_a_pass_that_moves_the_cursor_restarts_the_count_so_the_next_limit_defers_again(
        self, account, linked, sync_states, rate_limits
    ):
        job = _range_job(sync_states, linked)
        for _ in range(12):
            sync_states.defer(
                linked.id, Kind.HEALTH, job_id=job.job_id, retry_at=platform_clock().now(), now=platform_clock().now()
            )
            sync_states.set_status(linked.id, Kind.HEALTH, Status.QUEUED, job_id=job.job_id)
        account.fail(
            "get_daily_steps",
            garminconnect.GarminConnectTooManyRequestsError("429"),
            key=(_day(28).isoformat(), _day(55).isoformat()),
        )

        assert garmin_sync_service.run_sync(job, sync_states, rate_limits, will_retry=True) is None

        state = sync_states.get(linked.id, Kind.HEALTH)
        assert (state.status, state.cursor, state.deferrals_without_progress, state.error_code) == (
            Status.QUEUED,
            _day(28),
            1,
            None,
        )

    def test_a_deferred_range_resumes_at_its_cursor_once_the_limit_clears(
        self, account, linked, sync_states, rate_limits
    ):
        account.fail(
            "get_daily_steps",
            garminconnect.GarminConnectTooManyRequestsError("429"),
            key=(_day(28).isoformat(), _day(55).isoformat()),
        )
        job = _range_job(sync_states, linked)
        assert garmin_sync_service.run_sync(job, sync_states, rate_limits, will_retry=True) is None
        account.failures.clear()
        platform_clock().advance(garmin_constants.RATE_LIMIT_COOLDOWN_SECONDS + 1)
        assert rate_limits.rate_limited_until(linked.id) is None

        outcome = garmin_sync_service.run_sync(job, sync_states, rate_limits, will_retry=True)

        assert outcome is core_sync_runner.SyncOutcome.SYNCED
        assert sync_states.get(linked.id, Kind.HEALTH).status == Status.SUCCEEDED
        assert [window for (window,) in account.called("get_daily_steps")] == [
            (_day(0).isoformat(), _day(27).isoformat()),
            (_day(28).isoformat(), _day(55).isoformat()),
            (_day(28).isoformat(), _day(55).isoformat()),
            (_day(56).isoformat(), _day(59).isoformat()),
        ]

    def test_a_deferral_that_cannot_be_recorded_raises_out_of_the_pool_run(
        self, account, linked, sync_states, rate_limits, monkeypatch
    ):
        rate_limits.mark_rate_limited(linked.id)
        job = _range_job(sync_states, linked)
        monkeypatch.setattr(jasil_runtime.get_state(), "index_add", _down)

        with pytest.raises(core_attempt_state.StateUnavailableError):
            garmin_sync_service.run_sync(job, sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.HEALTH).status == Status.QUEUED
        assert sync_states.list_deferred(Kind.HEALTH) == []
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            sync_states.begin(linked.id, Kind.HEALTH, conflict="busy")

    def test_a_deferral_that_cannot_be_recorded_raises_out_of_the_durable_handler_for_a_retry(
        self, account, linked, sync_states, rate_limits, monkeypatch
    ):
        rate_limits.mark_rate_limited(linked.id)
        job = _range_job(sync_states, linked)
        monkeypatch.setattr(jasil_runtime.get_state(), "index_add", _down)

        with pytest.raises(core_attempt_state.StateUnavailableError):
            TestDurableHandler._registry().get(garmin_subscribers.SYNC_REQUESTED_SUBSCRIBER_ID)(
                TestDurableHandler._event(job, 1)
            )


def _down(*_args, **_kwargs):
    raise StateBackendUnavailableError("down")


class TestSyncFinishedNotification:
    """A health range sync tells its user when it ends, once, whichever way it ends; no other sync does."""

    @staticmethod
    def _notices(sessions, user) -> list[tuple[str, dict]]:
        return [(row.type, row.options) for row in notifications_of(sessions, user.id)]

    @staticmethod
    def _finished(outcome: str, error_code: str | None = None) -> tuple[int, dict]:
        return (
            notifications_constants.NotificationType.PROVIDER_SYNC_FINISHED.stored,
            {
                "provider": "garminconnect",
                "data": "health",
                "start_date": _day(0).isoformat(),
                "end_date": _day(59).isoformat(),
                "outcome": outcome,
                "error_code": error_code,
            },
        )

    def test_a_range_that_synced_is_reported_with_the_days_the_user_asked_for_and_pushed(
        self, account, linked, sync_states, rate_limits, committed_sessions, hints
    ):
        job = _range_job(sync_states, linked)

        garmin_sync_service.run_sync(job, sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.HEALTH).status == Status.SUCCEEDED
        assert self._notices(committed_sessions, linked) == [self._finished("succeeded")]
        (row,) = notifications_of(committed_sessions, linked.id)
        assert [hint for _, hint in hints if hint["message"] == "PROVIDER_SYNC_FINISHED_NOTIFICATION"] == [
            {"message": "PROVIDER_SYNC_FINISHED_NOTIFICATION", "notification_id": str(row.id)}
        ]

    def test_a_range_with_nothing_to_sync_is_reported_failed(
        self, account, unlinked, sync_states, rate_limits, committed_sessions
    ):
        job = _range_job(sync_states, unlinked)

        garmin_sync_service.run_sync(job, sync_states, rate_limits)

        assert self._notices(committed_sessions, unlinked) == [self._finished("failed")]

    def test_a_range_given_up_on_a_rate_limit_is_reported_with_its_reason(
        self, account, linked, sync_states, rate_limits, committed_sessions
    ):
        until = rate_limits.mark_rate_limited(linked.id)
        job = _range_job(sync_states, linked)
        for _ in range(core_sync_runner.MAX_DEFERRALS_WITHOUT_PROGRESS):
            sync_states.defer(linked.id, Kind.HEALTH, job_id=job.job_id, retry_at=until, now=platform_clock().now())
            sync_states.set_status(linked.id, Kind.HEALTH, Status.QUEUED, job_id=job.job_id)

        garmin_sync_service.run_sync(job, sync_states, rate_limits)

        assert self._notices(committed_sessions, linked) == [self._finished("failed", "too_many_requests")]

    def test_a_range_a_rate_limit_only_defers_is_not_reported(
        self, account, linked, sync_states, rate_limits, committed_sessions
    ):
        rate_limits.mark_rate_limited(linked.id)
        job = _range_job(sync_states, linked)

        garmin_sync_service.run_sync(job, sync_states, rate_limits, will_retry=True)

        assert notifications_of(committed_sessions, linked.id) == []

    def test_a_failure_nothing_retries_is_reported_and_still_raised(
        self, account, linked, sync_states, rate_limits, committed_sessions
    ):
        account.fail("get_daily_steps", RuntimeError("boom"))
        job = _range_job(sync_states, linked)

        with pytest.raises(RuntimeError):
            garmin_sync_service.run_sync(job, sync_states, rate_limits)

        assert self._notices(committed_sessions, linked) == [self._finished("failed")]

    def test_a_failure_a_worker_retries_is_not_reported(
        self, account, linked, sync_states, rate_limits, committed_sessions
    ):
        account.fail("get_daily_steps", RuntimeError("boom"))
        job = _range_job(sync_states, linked)

        with pytest.raises(RuntimeError):
            garmin_sync_service.run_sync(job, sync_states, rate_limits, will_retry=True)

        assert notifications_of(committed_sessions, linked.id) == []

    def test_a_pass_that_stops_at_its_budget_is_not_reported_until_the_last_one_ends(
        self, account, linked, sync_states, rate_limits, committed_sessions, monkeypatch
    ):
        job = _range_job(sync_states, linked)
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 0.0)

        first = garmin_sync_service.run_sync(job, sync_states, rate_limits)

        assert first is core_sync_runner.SyncOutcome.MORE_LEFT
        assert notifications_of(committed_sessions, linked.id) == []
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 100.0)
        garmin_sync_service.run_sync(job, sync_states, rate_limits)
        assert self._notices(committed_sessions, linked) == [self._finished("succeeded")]

    def test_a_dead_lettered_range_is_reported_once(self, account, linked, sync_states, committed_sessions, hints):
        job = _range_job(sync_states, linked)

        garmin_sync_service.close_dead_lettered_sync(job, sync_states)
        garmin_sync_service.close_dead_lettered_sync(job, sync_states)

        assert self._notices(committed_sessions, linked) == [self._finished("failed")]
        assert [hint["message"] for _, hint in hints].count("PROVIDER_SYNC_FINISHED_NOTIFICATION") == 1

    def test_a_dead_lettered_range_that_already_finished_is_not_reported_again(
        self, account, linked, sync_states, rate_limits, committed_sessions
    ):
        job = _range_job(sync_states, linked)
        garmin_sync_service.run_sync(job, sync_states, rate_limits)

        garmin_sync_service.close_dead_lettered_sync(job, sync_states)

        assert self._notices(committed_sessions, linked) == [self._finished("succeeded")]

    def test_a_range_whose_state_expired_is_reported_with_its_days_when_it_ends(
        self, account, linked, sync_states, rate_limits, committed_sessions
    ):
        job = garmin_events.SyncRequestedPayload(
            user_id=linked.id, job_id=uuid.uuid4(), kind=Kind.HEALTH, start_date=_day(0), end_date=_day(59)
        )

        garmin_sync_service.run_sync(job, sync_states, rate_limits)
        garmin_sync_service.close_dead_lettered_sync(job, sync_states)

        assert self._notices(committed_sessions, linked) == [self._finished("succeeded")]

    def test_a_range_whose_state_expired_after_a_newer_one_took_its_place_is_not_run_or_reported(
        self, account, linked, sync_states, rate_limits, committed_sessions
    ):
        newer = _range_job(sync_states, linked)
        jasil_runtime.get_state().delete(
            core_attempt_state.key("garmin", "sync:state", f"{linked.id}:{Kind.HEALTH.value}")
        )
        job = garmin_events.SyncRequestedPayload(
            user_id=linked.id, job_id=uuid.uuid4(), kind=Kind.HEALTH, start_date=_day(0), end_date=_day(59)
        )

        garmin_sync_service.run_sync(job, sync_states, rate_limits)
        garmin_sync_service.close_dead_lettered_sync(job, sync_states)

        assert account.calls == []
        assert notifications_of(committed_sessions, linked.id) == []
        assert (
            jasil_runtime.get_state().get(
                core_attempt_state.key("garmin", "sync:claim", f"{linked.id}:{Kind.HEALTH.value}")
            )
            == str(newer.job_id).encode()
        )

    @pytest.mark.parametrize("kind", [Kind.HEALTH_RECENT, Kind.GEAR, Kind.ACTIVITY_FILE])
    def test_no_other_kind_of_sync_is_reported(
        self, account, linked, sync_states, rate_limits, committed_sessions, kind
    ):
        job = garmin_events.SyncRequestedPayload(
            user_id=linked.id,
            job_id=sync_states.begin(linked.id, kind, conflict="busy").id,
            kind=kind,
            activity_id=uuid.uuid4() if kind == Kind.ACTIVITY_FILE else None,
            start_date=_today() if kind == Kind.HEALTH_RECENT else None,
            end_date=_today() if kind == Kind.HEALTH_RECENT else None,
        )

        garmin_sync_service.run_sync(job, sync_states, rate_limits)
        garmin_sync_service.close_dead_lettered_sync(job, sync_states)

        assert sync_states.get(linked.id, kind).status in {Status.SUCCEEDED, Status.FAILED}
        assert notifications_of(committed_sessions, linked.id) == []

    def test_a_notification_that_cannot_be_stored_does_not_fail_the_sync_that_ended(
        self, account, linked, sync_states, rate_limits, committed_sessions, monkeypatch
    ):
        def refuse(*args, **kwargs):
            raise OperationalError("insert", {}, Exception("down"))

        monkeypatch.setattr(notifications_integration, "create_provider_sync_finished_notification", refuse)
        job = _range_job(sync_states, linked)

        outcome = garmin_sync_service.run_sync(job, sync_states, rate_limits)

        assert outcome is core_sync_runner.SyncOutcome.SYNCED
        assert sync_states.get(linked.id, Kind.HEALTH).status == Status.SUCCEEDED
        assert notifications_of(committed_sessions, linked.id) == []

    def test_a_user_who_is_gone_does_not_fail_the_close_of_their_sync(self, account, sync_states):
        user_id = uuid.uuid4()
        job = sync_states.begin(user_id, Kind.HEALTH, conflict="busy", start_date=_day(0), end_date=_day(59))
        payload = garmin_events.SyncRequestedPayload(
            user_id=user_id, job_id=job.id, kind=Kind.HEALTH, start_date=_day(0), end_date=_day(59)
        )

        garmin_sync_service.close_dead_lettered_sync(payload, sync_states)

        assert sync_states.get(user_id, Kind.HEALTH).status == Status.FAILED


class TestHealthRangePasses:
    def test_a_durable_pass_stops_at_its_budget_and_the_continuation_resumes_at_the_cursor(
        self, account, linked, sync_states, monkeypatch
    ):
        job = _range_job(sync_states, linked)
        handler = TestDurableHandler._registry().get(garmin_subscribers.SYNC_REQUESTED_SUBSCRIBER_ID)
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 0.0)

        with pytest.raises(ContinueJob):
            handler(TestDurableHandler._event(job, 1))

        state = sync_states.get(linked.id, Kind.HEALTH)
        assert (state.status, state.cursor) == (Status.RUNNING, _day(28))
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 100.0)

        handler(TestDurableHandler._event(job, 1))

        assert sync_states.get(linked.id, Kind.HEALTH).status == Status.SUCCEEDED
        assert [window for (window,) in account.called("get_daily_steps")] == [
            (_day(0).isoformat(), _day(27).isoformat()),
            (_day(28).isoformat(), _day(55).isoformat()),
            (_day(56).isoformat(), _day(59).isoformat()),
        ]

    def test_an_in_process_pass_hands_the_next_one_to_the_back_of_the_pool(
        self, account, linked, sync_states, rate_limits, committed_sessions, sync_pool, monkeypatch
    ):
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 0.0)

        job = _request_health(committed_sessions, linked, _day(0), _day(59), sync_states, rate_limits)
        sync_pool.drain()

        assert sync_states.get(linked.id, Kind.HEALTH, job_id=job.id).status == Status.SUCCEEDED
        assert len(sync_pool.futures) == 3
        assert len(account.called("get_daily_steps")) == 3

    def test_an_in_process_pass_hands_the_next_one_to_the_redispatch_when_the_pool_is_full(
        self, account, linked, sync_states, rate_limits, committed_sessions, monkeypatch
    ):
        pool = _NoRoomForAContinuation()
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", pool)
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 0.0)

        job = _request_health(committed_sessions, linked, _day(0), _day(59), sync_states, rate_limits)
        pool.drain()

        assert len(pool.futures) == 1
        assert len(account.called("get_daily_steps")) == 1
        state = sync_states.get(linked.id, Kind.HEALTH, job_id=job.id)
        assert (state.status, state.retry_at, state.cursor, state.deferrals_without_progress) == (
            Status.QUEUED,
            None,
            _day(28),
            0,
        )
        [(user_id, job_id, due_at)] = sync_states.list_deferred(Kind.HEALTH)
        assert (user_id, job_id) == (linked.id, job.id)
        assert due_at <= platform_clock().now()
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            sync_states.begin(linked.id, Kind.HEALTH, conflict="busy")

        assert garmin_sync_service.redispatch_deferred_health_syncs(sync_states, rate_limits, platform_clock()) == 1
        pool.drain()
        pool.shutdown(wait=True)

        assert [window for (window,) in account.called("get_daily_steps")] == [
            (_day(0).isoformat(), _day(27).isoformat()),
            (_day(28).isoformat(), _day(55).isoformat()),
        ]
        state = sync_states.get(linked.id, Kind.HEALTH, job_id=job.id)
        assert (state.status, state.retry_at, state.cursor) == (Status.QUEUED, None, _day(56))
        assert [deferred[1] for deferred in sync_states.list_deferred(Kind.HEALTH)] == [job.id]


class _NoRoomForAContinuation(DrainedPool):
    """A pool that takes a sync but has no room for the next pass it queues."""

    def __init__(self) -> None:
        super().__init__("test-garmin-no-room")

    def submit_if_running(self, run, /, *args, **kwargs):
        raise core_local_pool.PoolFullError("full")


class _FullPool(core_local_pool.BoundedPool):
    """A pool that refuses every job, as a full one does."""

    def __init__(self) -> None:
        super().__init__("test-garmin-full", workers=1, max_pending=1)

    def submit_waiting(self, wait_seconds, run, /, *args, **kwargs):
        raise core_local_pool.PoolFullError("full")


class TestRedispatch:
    @staticmethod
    def _deferred(sync_states, user, *, due_in: timedelta = timedelta(seconds=-1)):
        job = _range_job(sync_states, user)
        sync_states.set_status(user.id, Kind.HEALTH, Status.RUNNING, job_id=job.job_id, cursor=_day(28))
        retry_at = platform_clock().now() + due_in
        sync_states.defer(user.id, Kind.HEALTH, job_id=job.job_id, retry_at=retry_at, now=platform_clock().now())
        return job, retry_at

    @staticmethod
    def _redispatch(sync_states, rate_limits):
        return garmin_sync_service.redispatch_deferred_health_syncs(sync_states, rate_limits, platform_clock())

    def test_a_sync_not_yet_due_is_left_waiting(self, linked, sync_states, rate_limits, durable):
        job, retry_at = self._deferred(sync_states, linked, due_in=timedelta(minutes=10))

        assert self._redispatch(sync_states, rate_limits) == 0

        assert durable == []
        assert sync_states.get(linked.id, Kind.HEALTH).retry_at == retry_at
        assert sync_states.list_deferred(Kind.HEALTH) == [(linked.id, job.job_id, retry_at)]

    def test_a_sync_deferred_past_the_states_lifetime_is_published_when_due(
        self, linked, sync_states, rate_limits, durable
    ):
        job, _retry_at = self._deferred(sync_states, linked, due_in=timedelta(hours=2))

        platform_clock().advance(2 * 3600 + 1)

        assert self._redispatch(sync_states, rate_limits) == 1
        [event] = durable
        assert event.payload["job_id"] == str(job.job_id)

    def test_a_due_sync_is_published_once_for_a_worker_from_its_cursor(self, linked, sync_states, rate_limits, durable):
        job, _retry_at = self._deferred(sync_states, linked)

        assert self._redispatch(sync_states, rate_limits) == 1
        assert self._redispatch(sync_states, rate_limits) == 0

        [event] = durable
        assert event.source == garmin_constants.SYNC_SOURCE_SCHEDULER
        assert event.payload == {
            "user_id": str(linked.id),
            "job_id": str(job.job_id),
            "kind": "health",
            "start_date": _day(0).isoformat(),
            "end_date": _day(59).isoformat(),
            "activity_id": None,
        }
        state = sync_states.get(linked.id, Kind.HEALTH)
        assert (state.status, state.retry_at, state.cursor, state.deferrals_without_progress) == (
            Status.QUEUED,
            None,
            _day(28),
            1,
        )
        assert sync_states.list_deferred(Kind.HEALTH) == []

    def test_without_durable_jobs_a_due_sync_runs_on_the_pool_from_its_cursor(
        self, account, linked, sync_states, rate_limits, sync_pool
    ):
        self._deferred(sync_states, linked)

        assert self._redispatch(sync_states, rate_limits) == 1
        sync_pool.drain()

        assert sync_states.get(linked.id, Kind.HEALTH).status == Status.SUCCEEDED
        assert [window for (window,) in account.called("get_daily_steps")] == [
            (_day(28).isoformat(), _day(55).isoformat()),
            (_day(56).isoformat(), _day(59).isoformat()),
        ]
        assert sync_states.list_deferred(Kind.HEALTH) == []

    def test_a_full_pool_keeps_the_sync_waiting_without_counting_it(
        self, linked, sync_states, rate_limits, monkeypatch
    ):
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", _FullPool())
        job, retry_at = self._deferred(sync_states, linked)

        assert self._redispatch(sync_states, rate_limits) == 0

        state = sync_states.get(linked.id, Kind.HEALTH)
        assert (state.status, state.retry_at, state.deferrals_without_progress) == (Status.QUEUED, retry_at, 1)
        assert sync_states.list_deferred(Kind.HEALTH) == [(linked.id, job.job_id, retry_at)]

    def test_a_failed_publish_keeps_the_sync_waiting(self, linked, sync_states, rate_limits, durable, monkeypatch):
        def refuse(*_args, **_kwargs):
            raise OperationalError("INSERT", {}, Exception("database down"))

        monkeypatch.setattr(garmin_event_publishers, "publish_sync_requested", refuse)
        job, retry_at = self._deferred(sync_states, linked)

        assert self._redispatch(sync_states, rate_limits) == 0

        assert sync_states.get(linked.id, Kind.HEALTH).retry_at == retry_at
        assert sync_states.list_deferred(Kind.HEALTH) == [(linked.id, job.job_id, retry_at)]

    def test_a_sync_whose_state_is_gone_is_dropped(self, linked, sync_states, rate_limits, durable):
        self._deferred(sync_states, linked)
        jasil_runtime.get_state().delete(
            core_attempt_state.key("garmin", "sync:state", f"{linked.id}:{Kind.HEALTH.value}")
        )

        assert self._redispatch(sync_states, rate_limits) == 0

        assert durable == []
        assert sync_states.list_deferred(Kind.HEALTH) == []

    def test_a_sync_that_finished_meanwhile_is_dropped(self, linked, sync_states, rate_limits, durable):
        job, _retry_at = self._deferred(sync_states, linked)
        sync_states.set_status(linked.id, Kind.HEALTH, Status.FAILED, job_id=job.job_id)

        assert self._redispatch(sync_states, rate_limits) == 0

        assert durable == []
        assert sync_states.list_deferred(Kind.HEALTH) == []
