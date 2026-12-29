"""Queueing and running the health syncs of a provider the health code does not know, on the real database.

The provider is registered only here, so these tests are the proof that a new one adds nothing to ``health``.
"""

import dataclasses
import threading
import uuid
from datetime import date, timedelta
from decimal import Decimal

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
import core.job_status as core_job_status
import core.local_pool as core_local_pool
import core.sync_runner as core_sync_runner
import core.timezone as core_timezone
import modules.health.health_data_sources.models as sources_models
import modules.health.health_ingestion.constants as constants
import modules.health.health_ingestion.contracts as contracts
import modules.health.health_ingestion.event_publishers as event_publishers
import modules.health.health_ingestion.events as events
import modules.health.health_ingestion.provider_registry as health_ingestion_provider_registry
import modules.health.health_ingestion.subscribers as subscribers
import modules.health.health_ingestion.sync_service as sync_service
import modules.health.health_ingestion.sync_state_store as sync_state_store
import modules.health.health_sleep.contracts as sleep_contracts
import modules.health.health_sleep.models as sleep_models
import modules.health.health_steps.models as steps_models
import modules.health.health_water.contracts as water_contracts
import modules.health.health_water.models as water_models
import modules.health.health_weight.contracts as weight_contracts
import modules.health.health_weight.models as weight_models
import modules.notifications.constants as notifications_constants
import modules.notifications.integration_service as notifications_integration
import modules.notifications.models as notifications_models
from tests._factories.users import limit_account
from tests._helpers.clock import platform_clock
from tests._helpers.pools import DrainedPool
from tests.health.health_ingestion.conftest import PROVIDER

Status = core_job_status.JobState
Outcome = core_sync_runner.SyncOutcome
RANGE = sync_state_store.sync_kind(PROVIDER, recent=False)
RECENT = sync_state_store.sync_kind(PROVIDER, recent=True)


def _today() -> date:
    """The day the tests' users (UTC) are in, read from the platform clock as the code reads it."""
    return core_timezone.today_in(core_timezone.or_default("UTC"))


def _day(offset: int) -> date:
    return date(2026, 1, 1) + timedelta(days=offset)


def _payload(user_id, job_id=None, *, first=None, last=None, recent=False) -> events.HealthSyncRequestedPayload:
    return events.HealthSyncRequestedPayload(
        user_id=user_id,
        job_id=job_id or uuid.uuid4(),
        provider=PROVIDER,
        recent=recent,
        start_date=first or _day(0),
        end_date=last or _day(59),
    )


def _range_job(states, user) -> events.HealthSyncRequestedPayload:
    """Claim a sixty-day range, which is three windows of the provider."""
    job = states.begin(user.id, RANGE, conflict="busy", start_date=_day(0), end_date=_day(59))
    return _payload(user.id, job.id)


def _recent_job(states, user) -> events.HealthSyncRequestedPayload:
    job = states.begin(user.id, RECENT, conflict="busy")
    return _payload(user.id, job.id, first=_today(), last=_today(), recent=True)


def _limited(minutes: int = 15) -> core_exceptions.TooManyRequestsError:
    return core_exceptions.TooManyRequestsError(
        "slow down",
        scope=core_exceptions.TooManyRequestsScope.PROVIDER,
        retry_at=platform_clock().now().replace(microsecond=0) + timedelta(minutes=minutes),
    )


def _request(sessions, user, first, last, states):
    with sessions() as db:
        return sync_service.request_range_sync(PROVIDER, user.id, first, last, states, db)


def _event(job, retry_count: int = 1) -> Event:
    return Event(
        event_id="evt-1",
        event_type=events.HEALTH_SYNC_REQUESTED,
        source="test",
        timestamp="2026-10-31T00:00:00+00:00",
        payload=job.model_dump(mode="json"),
        retry_count=retry_count,
        max_attempts=3,
    )


def _registry() -> JobHandlerRegistry:
    registry = JobHandlerRegistry()
    subscribers.register_durable_handlers(registry)
    return registry


def _handle(job, retry_count: int = 1) -> None:
    _registry().get(subscribers.SYNC_REQUESTED_SUBSCRIBER_ID)(_event(job, retry_count))


def _down(*_args, **_kwargs):
    raise StateBackendUnavailableError("down")


def _is_claimed(states, user, kind=RANGE) -> bool:
    """Whether a sync of a kind still holds its claim; one that does not is claimed by asking."""
    try:
        states.begin(user.id, kind, conflict="busy")
    except core_exceptions.JobAlreadyRunningError:
        return True
    return False


@pytest.fixture
def durable(monkeypatch) -> list[Event]:
    """Switch durable jobs on and collect the ``health.sync_requested`` events published for a worker."""
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    published: list[Event] = []
    jasil_runtime.get_active_platform().events.subscribe(events.HEALTH_SYNC_REQUESTED, published.append)
    return published


class TestRequest:
    def test_a_range_is_published_for_a_worker_and_not_run_here(
        self, provider, linked, states, committed_sessions, durable
    ):
        first, today = _today() - timedelta(days=2), _today()

        result = _request(committed_sessions, linked, first, today, states)

        [event] = durable
        assert event.source == constants.SYNC_SOURCE_API
        assert event.payload == {
            "user_id": str(linked.id),
            "job_id": str(result.id),
            "provider": PROVIDER,
            "recent": False,
            "start_date": first.isoformat(),
            "end_date": today.isoformat(),
        }
        assert (result.kind, result.provider, result.recent, result.status) == (
            "health_sync",
            PROVIDER,
            False,
            Status.QUEUED,
        )
        assert (result.start_date, result.end_date) == (first, today)
        assert provider.windows == []

    def test_a_second_range_is_a_conflict_and_other_users_are_not_blocked(
        self, linked, make_linked, states, committed_sessions, durable
    ):
        _request(committed_sessions, linked, _today(), _today(), states)

        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            _request(committed_sessions, linked, _today(), _today(), states)
        _request(committed_sessions, make_linked(), _today(), _today(), states)

        assert len(durable) == 2

    def test_a_range_a_full_pool_refuses_is_failed_and_frees_its_claim(
        self, linked, states, committed_sessions, held_pool, monkeypatch
    ):
        monkeypatch.setattr(sync_service, "_sync_pool", held_pool.with_held_worker(1))

        with pytest.raises(core_exceptions.ServiceUnavailableError):
            _request(committed_sessions, linked, _today(), _today(), states)

        assert states.get(linked.id, RANGE).status == Status.FAILED
        assert not _is_claimed(states, linked)

    def test_a_range_reaches_the_earliest_day_and_no_further(self, linked, states, committed_sessions, durable):
        earliest = core_sync_runner.EARLIEST_SYNC_DATE

        with pytest.raises(core_exceptions.InvalidInputError, match="2000-01-01"):
            _request(committed_sessions, linked, earliest - timedelta(days=1), _today(), states)
        with pytest.raises(core_exceptions.InvalidInputError, match="future"):
            _request(committed_sessions, linked, _today(), _today() + timedelta(days=1), states)
        assert (durable, states.get(linked.id, RANGE)) == ([], None)

        _request(committed_sessions, linked, earliest, _today(), states)
        assert len(durable) == 1

    @pytest.mark.parametrize(("detail_days", "reach"), [(0, core_sync_runner.LIMITED_SYNC_DAYS), (7, 7), (90, 90)])
    def test_a_range_of_an_account_that_may_not_import_in_bulk_reaches_only_its_health_days(
        self, linked, states, committed_sessions, durable, detail_days, reach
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
            _request(committed_sessions, linked, first - timedelta(days=1), _today(), states)
        assert durable == []

        _request(committed_sessions, linked, first, _today(), states)
        assert len(durable) == 1


class TestFirstSync:
    """What linking a provider queues."""

    def _window(self, durable) -> tuple[str, str]:
        [event] = durable
        assert (event.source, event.payload["recent"]) == (constants.SYNC_SOURCE_LINK, False)
        return event.payload["start_date"], event.payload["end_date"]

    def test_the_last_ninety_days_are_queued(self, linked, states, durable):
        sync_service.request_first_sync(PROVIDER, linked.id, states)

        assert self._window(durable) == ((_today() - timedelta(days=89)).isoformat(), _today().isoformat())

    def test_an_account_that_may_not_reach_so_far_gets_the_days_it_may(
        self, linked, states, durable, committed_sessions
    ):
        limit_account(committed_sessions, linked.id, bulk_import_allowed=False, health_detail_days=14)

        sync_service.request_first_sync(PROVIDER, linked.id, states)

        assert self._window(durable)[0] == (_today() - timedelta(days=14)).isoformat()

    @pytest.mark.parametrize("waits", [True, False], ids=["waiting-for-a-rate-limit", "queued"])
    def test_a_range_pending_from_before_the_link_is_ended_and_never_runs(
        self, provider, linked, states, durable, committed_sessions, waits
    ):
        old = _range_job(states, linked)
        if waits:
            now = platform_clock().now()
            states.defer(linked.id, RANGE, job_id=old.job_id, retry_at=now + timedelta(seconds=1), now=now)

        sync_service.request_first_sync(PROVIDER, linked.id, states)

        assert self._window(durable) == ((_today() - timedelta(days=89)).isoformat(), _today().isoformat())
        platform_clock().advance(2)
        assert sync_service.redispatch_deferred(states, platform_clock()) == 0
        assert sync_service.run_sync(old, states) is None
        assert provider.windows == []
        assert states.get(linked.id, RANGE).start_date == _today() - timedelta(days=89)

    @pytest.mark.parametrize("recent", [False, True], ids=["range", "recent"])
    def test_a_sync_running_when_the_provider_is_linked_again_stores_nothing_more(
        self, provider, linked, states, durable, committed_sessions, recent
    ):
        old = _recent_job(states, linked) if recent else _range_job(states, linked)
        last_window = old.start_date if recent else _day(28)

        def link_again(first_day: date) -> None:
            if first_day == last_window:
                sync_service.request_first_sync(PROVIDER, linked.id, states)

        provider.on_window = link_again

        assert sync_service.run_sync(old, states) is None

        assert provider.windows[-1][0] == last_window
        with committed_sessions() as db:
            stored = list(db.scalars(select(steps_models.HealthSteps.date)))
        assert stored == ([] if recent else [_day(0)])
        assert self._window(durable)[1] == _today().isoformat()
        assert states.get(linked.id, RANGE).status is Status.QUEUED
        assert len(_notices(committed_sessions, linked)) == (0 if recent else 1)

    def test_a_sync_called_off_with_no_newer_one_is_not_reported_twice(
        self, provider, linked, states, committed_sessions
    ):
        old = _range_job(states, linked)
        provider.on_window = lambda _first_day: states.close_pending(linked.id, RANGE, job_id=old.job_id)

        assert sync_service.run_sync(old, states) is None

        assert states.get(linked.id, RANGE).status is Status.FAILED
        assert _notices(committed_sessions, linked) == []

    def test_the_user_is_told_which_range_the_link_ended(self, linked, states, durable, committed_sessions):
        _range_job(states, linked)

        sync_service.request_first_sync(PROVIDER, linked.id, states)

        with committed_sessions() as db:
            [notification] = db.scalars(select(notifications_models.Notification))
        assert (
            notification.options["outcome"],
            notification.options["start_date"],
            notification.options["end_date"],
        ) == (
            "failed",
            _day(0).isoformat(),
            _day(59).isoformat(),
        )


class TestReadJob:
    def _read(self, job):
        return sync_service.read_sync_job(job, jasil_runtime.get_state())

    def test_a_range_reads_with_its_provider_and_dates(self, linked, states):
        job = states.begin(linked.id, RANGE, conflict="busy", start_date=_day(0), end_date=_day(3))

        read = self._read(job)

        assert (read.id, read.kind, read.provider, read.recent) == (job.id, "health_sync", PROVIDER, False)
        assert (read.start_date, read.end_date, read.retry_after) == (_day(0), _day(3), None)

    def test_a_recent_pull_says_so_and_has_no_dates(self, linked, states):
        read = self._read(states.begin(linked.id, RECENT, conflict="busy"))

        assert (read.provider, read.recent, read.start_date, read.end_date) == (PROVIDER, True, None, None)

    def test_a_deferred_range_reads_with_when_it_runs_again(self, linked, states):
        job = states.begin(linked.id, RANGE, conflict="busy")
        now = platform_clock().now()
        states.defer(linked.id, RANGE, job_id=job.id, retry_at=now + timedelta(minutes=15), now=now)

        assert self._read(job).retry_after == now + timedelta(minutes=15)

    def test_a_range_given_up_reads_with_its_reason(self, linked, states):
        job = states.begin(linked.id, RANGE, conflict="busy")
        states.set_status(linked.id, RANGE, Status.FAILED, job_id=job.id, error_code="too_many_requests")

        assert self._read(job).error_code == "too_many_requests"

    def test_an_expired_job_reads_as_gone(self, linked, states):
        job = states.begin(linked.id, RANGE, conflict="busy")
        jasil_runtime.get_state().delete(core_attempt_state.key("health", "sync:state", job.subject))

        assert self._read(job) is None


class TestStorage:
    def test_every_kind_of_record_is_stored_with_the_providers_source_and_the_browser_is_told(
        self, provider, linked, states, committed_sessions, hints
    ):
        day = _day(0)
        provider.batches[day] = contracts.HealthBatch(
            sleep=[sleep_contracts.HealthSleepImport(date=day, total_sleep_seconds=28800, sleep_score_overall=80)],
            weight=[weight_contracts.HealthWeightImport(date=day, weight_kg=75.0, bmi=19.5)],
            water=[water_contracts.HealthWaterImport(date=day, amount_ml=900)],
        )

        assert sync_service.run_sync(_range_job(states, linked), states) is Outcome.SYNCED

        with committed_sessions() as db:
            [source] = db.scalars(
                select(sources_models.HealthDataSource).where(sources_models.HealthDataSource.provider == PROVIDER)
            )
            night = db.scalars(select(sleep_models.HealthSleep)).one()
            weight = db.scalars(select(weight_models.HealthWeight)).one()
            water = db.scalars(select(water_models.HealthWater)).one()
            steps = db.scalars(select(steps_models.HealthSteps)).all()
        assert (source.kind, source.user_id) == ("provider", linked.id)
        assert {(row.source, row.data_source_id) for row in (night, weight, water, *steps)} == {(PROVIDER, source.id)}
        assert (night.sleep_score_overall, night.sleep_score_origin) == (80, "provider")
        assert (weight.bmi, water.amount_ml) == (Decimal("19.50"), Decimal(900))
        messages = [hint["message"] for _, hint in hints]
        assert {"JOB_STATUS_CHANGED", "HEALTH_CHANGED"} <= set(messages)

    def test_days_synced_twice_are_left_as_they_are(self, linked, states, committed_sessions):
        for _ in range(2):
            sync_service.run_sync(_range_job(states, linked), states)

        with committed_sessions() as db:
            assert [row.version for row in db.scalars(select(steps_models.HealthSteps))] == [1, 1, 1]

    def test_what_was_fetched_before_a_failure_is_kept(self, provider, linked, states, committed_sessions):
        provider.batches[_day(0)] = contracts.HealthBatch(
            weight=[weight_contracts.HealthWeightImport(date=_day(0), weight_kg=75.0)]
        )
        provider.failures[_day(0)] = RuntimeError("boom")

        with pytest.raises(RuntimeError, match="boom"):
            sync_service.run_sync(_range_job(states, linked), states)

        with committed_sessions() as db:
            assert db.scalars(select(weight_models.HealthWeight.weight_kg)).all() == [75]

    def test_the_account_is_opened_once_for_all_the_windows_of_a_pass(self, provider, linked, states):
        sync_service.run_sync(_range_job(states, linked), states)

        assert (provider.opened, len(provider.windows)) == (1, 3)

    def test_a_window_without_a_record_gives_the_user_no_source(self, provider, linked, states, committed_sessions):
        provider.batches = {_day(offset): contracts.HealthBatch() for offset in (0, 28, 56)}

        assert sync_service.run_sync(_range_job(states, linked), states) is Outcome.SYNCED

        with committed_sessions() as db:
            kinds = db.scalars(select(sources_models.HealthDataSource.kind)).all()
        assert kinds == ["manual"]


class TestRun:
    def test_an_account_that_is_not_linked_fails_the_sync_and_frees_its_claim(self, provider, linked, states, hints):
        provider.linked.clear()

        assert sync_service.run_sync(_range_job(states, linked), states) is Outcome.NOTHING

        assert states.get(linked.id, RANGE).status == Status.FAILED
        assert "HEALTH_CHANGED" not in [hint["message"] for _, hint in hints]
        assert not _is_claimed(states, linked)

    def test_a_provider_that_is_not_registered_fails_the_sync(self, provider, linked, states, monkeypatch):
        monkeypatch.setattr(sync_service.health_ingestion_provider_registry, "_providers", {})

        assert sync_service.run_sync(_range_job(states, linked), states) is Outcome.NOTHING

    @pytest.mark.parametrize(("retry_count", "status"), [(1, Status.QUEUED), (3, Status.FAILED)])
    def test_a_failed_sync_is_retried_only_while_attempts_remain(self, provider, linked, states, retry_count, status):
        provider.failures[None] = RuntimeError("boom")
        job = _range_job(states, linked)

        with pytest.raises(RuntimeError):
            _handle(job, retry_count)

        assert states.get(linked.id, RANGE).status == status
        assert _is_claimed(states, linked) is (status == Status.QUEUED)

    def test_a_rate_limited_recent_pull_is_failed_not_deferred(self, provider, linked, states):
        provider.failures[None] = _limited()

        sync_service.run_sync(_recent_job(states, linked), states, will_retry=True)

        state = states.get(linked.id, RECENT)
        assert (state.status, state.retry_at) == (Status.FAILED, None)
        assert states.list_deferred(RECENT) == []

    def test_a_range_whose_state_expired_is_fetched_from_its_first_day_and_recorded(self, provider, linked, states):
        job = _payload(linked.id, last=_day(0))

        assert sync_service.run_sync(job, states) is Outcome.SYNCED

        assert provider.windows == [(_day(0), _day(0))]
        state = states.get(linked.id, RANGE, job_id=job.job_id)
        assert (state.status, state.start_date, state.end_date) == (Status.SUCCEEDED, _day(0), _day(0))

    def test_a_range_a_newer_one_superseded_is_not_run_or_reported(self, provider, linked, states, committed_sessions):
        newer = _range_job(states, linked)
        jasil_runtime.get_state().delete(core_attempt_state.key("health", "sync:state", f"{linked.id}:{RANGE}"))
        old = _payload(linked.id)

        sync_service.run_sync(old, states)
        sync_service.close_dead_lettered_sync(old, states)

        assert provider.windows == []
        assert _notices(committed_sessions, linked) == []
        claim = jasil_runtime.get_state().get(core_attempt_state.key("health", "sync:claim", f"{linked.id}:{RANGE}"))
        assert claim == str(newer.job_id).encode()


class TestDeferral:
    """A range that meets the provider's rate limit waits for it, then resumes where it stopped."""

    def test_a_limit_mid_range_defers_the_sync_with_its_cursor(self, provider, linked, states, hints):
        limit = provider.failures[_day(28)] = _limited()
        job = _range_job(states, linked)

        assert sync_service.run_sync(job, states, will_retry=True) is None

        state = states.get(linked.id, RANGE)
        assert (state.status, state.cursor, state.deferrals_without_progress) == (Status.QUEUED, _day(28), 1)
        assert state.retry_at == limit.retry_at
        assert states.list_deferred(RANGE) == [(linked.id, job.job_id, limit.retry_at)]
        assert "HEALTH_CHANGED" not in [hint["message"] for _, hint in hints]
        assert _is_claimed(states, linked)

    def test_it_resumes_at_its_cursor_once_the_limit_clears(self, provider, linked, states):
        provider.failures[_day(28)] = _limited()
        job = _range_job(states, linked)
        sync_service.run_sync(job, states, will_retry=True)
        provider.failures.clear()

        assert sync_service.run_sync(job, states, will_retry=True) is Outcome.SYNCED

        assert provider.windows == [
            (_day(0), _day(27)),
            (_day(28), _day(55)),
            (_day(28), _day(55)),
            (_day(56), _day(59)),
        ]

    def test_the_twelfth_deferral_without_progress_still_waits_and_the_next_limit_fails_the_sync(
        self, provider, linked, states, committed_sessions
    ):
        limit = provider.failures[None] = _limited()
        job = _range_job(states, linked)
        # Literals on purpose: they pin the give-up at twelve deferrals without progress.
        for _ in range(11):
            states.defer(linked.id, RANGE, job_id=job.job_id, retry_at=limit.retry_at, now=platform_clock().now())
            states.set_status(linked.id, RANGE, Status.QUEUED, job_id=job.job_id)

        sync_service.run_sync(job, states)
        state = states.get(linked.id, RANGE)
        assert (state.status, state.deferrals_without_progress, state.error_code) == (Status.QUEUED, 12, None)

        sync_service.run_sync(job, states)
        state = states.get(linked.id, RANGE)
        assert (state.status, state.error_code) == (Status.FAILED, "too_many_requests")
        assert _notices(committed_sessions, linked) == [_finished("failed", "too_many_requests")]
        assert not _is_claimed(states, linked)

    @pytest.mark.parametrize("run", [sync_service.run_sync, lambda job, _states: _handle(job)], ids=["pool", "worker"])
    def test_a_deferral_that_cannot_be_recorded_raises(self, provider, linked, states, monkeypatch, run):
        provider.failures[None] = _limited()
        job = _range_job(states, linked)
        monkeypatch.setattr(jasil_runtime.get_state(), "index_add", _down)

        with pytest.raises(core_attempt_state.StateUnavailableError):
            run(job, states)

        assert states.get(linked.id, RANGE).status == Status.QUEUED
        assert _is_claimed(states, linked)


def _notices(sessions, user) -> list[tuple[int, dict]]:
    with sessions() as db:
        rows = db.scalars(
            select(notifications_models.Notification)
            .where(notifications_models.Notification.user_id == user.id)
            .order_by(notifications_models.Notification.created_at)
        )
        return [(row.type, row.options) for row in rows]


def _finished(outcome: str, error_code: str | None = None) -> tuple[int, dict]:
    return (
        notifications_constants.NotificationType.PROVIDER_SYNC_FINISHED.stored,
        {
            "provider": PROVIDER,
            "data": "health",
            "start_date": _day(0).isoformat(),
            "end_date": _day(59).isoformat(),
            "outcome": outcome,
            "error_code": error_code,
        },
    )


class TestFinishedNotification:
    """A range tells its user when it ends, once, whichever way it ends; the recent pull never does."""

    def test_a_range_that_synced_is_reported_and_pushed(self, linked, states, committed_sessions, hints):
        sync_service.run_sync(_range_job(states, linked), states)

        assert _notices(committed_sessions, linked) == [_finished("succeeded")]
        assert [hint["message"] for _, hint in hints].count("PROVIDER_SYNC_FINISHED_NOTIFICATION") == 1

    def test_a_range_a_limit_only_defers_is_not_reported(self, provider, linked, states, committed_sessions):
        provider.failures[None] = _limited()

        sync_service.run_sync(_range_job(states, linked), states)

        assert _notices(committed_sessions, linked) == []

    @pytest.mark.parametrize("will_retry", [True, False])
    def test_a_failure_is_reported_only_when_nothing_retries_it(
        self, provider, linked, states, committed_sessions, will_retry
    ):
        provider.failures[None] = RuntimeError("boom")

        with pytest.raises(RuntimeError):
            sync_service.run_sync(_range_job(states, linked), states, will_retry=will_retry)

        assert _notices(committed_sessions, linked) == ([] if will_retry else [_finished("failed")])

    def test_a_dead_lettered_range_is_failed_and_reported_once(self, linked, states, committed_sessions):
        job = _range_job(states, linked)
        close = _registry().dead_letter_callback(subscribers.SYNC_REQUESTED_SUBSCRIBER_ID)

        close(_event(job, 3), "lease expired")
        close(_event(job, 3), "lease expired")

        assert states.get(linked.id, RANGE).status == Status.FAILED
        assert _notices(committed_sessions, linked) == [_finished("failed")]

    def test_a_dead_lettered_range_that_already_finished_is_left_alone(self, linked, states, committed_sessions):
        job = _range_job(states, linked)
        sync_service.run_sync(job, states)

        sync_service.close_dead_lettered_sync(job, states)

        assert states.get(linked.id, RANGE).status == Status.SUCCEEDED
        assert _notices(committed_sessions, linked) == [_finished("succeeded")]

    def test_a_recent_pull_is_not_reported(self, linked, states, committed_sessions):
        sync_service.run_sync(_recent_job(states, linked), states)

        assert states.get(linked.id, RECENT).status == Status.SUCCEEDED
        assert _notices(committed_sessions, linked) == []

    def test_a_notification_that_cannot_be_stored_does_not_fail_the_sync(self, linked, states, monkeypatch):
        def refuse(*args, **kwargs):
            raise OperationalError("insert", {}, Exception("down"))

        monkeypatch.setattr(notifications_integration, "create_provider_sync_finished_notification", refuse)

        assert sync_service.run_sync(_range_job(states, linked), states) is Outcome.SYNCED

    def test_a_user_who_is_gone_does_not_fail_the_close_of_their_sync(self, provider, states):
        user_id = uuid.uuid4()
        job = states.begin(user_id, RANGE, conflict="busy", start_date=_day(0), end_date=_day(59))

        sync_service.close_dead_lettered_sync(_payload(user_id, job.id), states)

        assert states.get(user_id, RANGE).status == Status.FAILED


class _NoRoomForAContinuation(DrainedPool):
    """A pool that takes a sync but has no room for the next pass it queues."""

    def submit_if_running(self, run, /, *args, **kwargs):
        raise core_local_pool.PoolFullError("full")


class TestPasses:
    def test_a_durable_pass_stops_at_its_budget_and_the_continuation_resumes_at_the_cursor(
        self, provider, linked, states, committed_sessions, monkeypatch
    ):
        job = _range_job(states, linked)
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 0.0)

        with pytest.raises(ContinueJob):
            _handle(job)

        state = states.get(linked.id, RANGE)
        assert (state.status, state.cursor) == (Status.RUNNING, _day(28))
        assert _notices(committed_sessions, linked) == []
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 100.0)

        _handle(job)

        assert states.get(linked.id, RANGE).status == Status.SUCCEEDED
        assert provider.windows == [(_day(0), _day(27)), (_day(28), _day(55)), (_day(56), _day(59))]
        assert _notices(committed_sessions, linked) == [_finished("succeeded")]

    def test_an_in_process_pass_hands_the_next_one_to_the_back_of_the_pool(
        self, provider, linked, states, committed_sessions, pool, monkeypatch
    ):
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 0.0)

        _request(committed_sessions, linked, _day(0), _day(59), states)
        pool.drain()

        assert states.get(linked.id, RANGE).status == Status.SUCCEEDED
        assert (len(pool.futures), len(provider.windows)) == (3, 3)

    def test_a_full_pool_leaves_the_next_pass_to_the_redispatch(
        self, provider, linked, states, committed_sessions, monkeypatch
    ):
        pool = _NoRoomForAContinuation()
        monkeypatch.setattr(sync_service, "_sync_pool", pool)
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 0.0)

        job = _request(committed_sessions, linked, _day(0), _day(59), states)
        pool.drain()

        state = states.get(linked.id, RANGE, job_id=job.id)
        assert (state.status, state.retry_at, state.cursor) == (Status.QUEUED, None, _day(28))
        assert state.deferrals_without_progress == 0
        assert _is_claimed(states, linked)

        assert sync_service.redispatch_deferred(states, platform_clock()) == 1
        pool.drain()
        pool.shutdown(wait=True)

        assert provider.windows == [(_day(0), _day(27)), (_day(28), _day(55))]
        assert states.get(linked.id, RANGE, job_id=job.id).cursor == _day(56)


class TestRedispatch:
    @staticmethod
    def _deferred(states, user, *, due_in: timedelta = timedelta(seconds=-1)):
        job = _range_job(states, user)
        states.set_status(user.id, RANGE, Status.RUNNING, job_id=job.job_id, cursor=_day(28))
        retry_at = platform_clock().now() + due_in
        states.defer(user.id, RANGE, job_id=job.job_id, retry_at=retry_at, now=platform_clock().now())
        return job, retry_at

    def test_a_sync_is_published_once_when_it_is_due_even_past_the_states_lifetime(
        self, provider, linked, states, durable
    ):
        job, retry_at = self._deferred(states, linked, due_in=timedelta(hours=2))
        assert sync_service.redispatch_deferred(states, platform_clock()) == 0
        assert (durable, states.get(linked.id, RANGE).retry_at) == ([], retry_at)

        platform_clock().advance(2 * 3600 + 1)

        assert sync_service.redispatch_deferred(states, platform_clock()) == 1
        assert sync_service.redispatch_deferred(states, platform_clock()) == 0
        [event] = durable
        assert event.source == constants.SYNC_SOURCE_SCHEDULER
        assert event.payload == job.model_dump(mode="json")
        state = states.get(linked.id, RANGE)
        assert (state.status, state.retry_at, state.cursor) == (Status.QUEUED, None, _day(28))

    def test_without_durable_jobs_a_due_sync_runs_on_the_pool_from_its_cursor(self, provider, linked, states, pool):
        self._deferred(states, linked)

        assert sync_service.redispatch_deferred(states, platform_clock()) == 1
        pool.drain()

        assert states.get(linked.id, RANGE).status == Status.SUCCEEDED
        assert provider.windows == [(_day(28), _day(55)), (_day(56), _day(59))]

    def test_a_full_pool_keeps_the_sync_waiting_without_counting_it(
        self, provider, linked, states, held_pool, monkeypatch
    ):
        monkeypatch.setattr(sync_service, "_sync_pool", held_pool.with_held_worker(1))
        job, retry_at = self._deferred(states, linked)

        assert sync_service.redispatch_deferred(states, platform_clock()) == 0

        assert states.get(linked.id, RANGE).deferrals_without_progress == 1
        assert states.list_deferred(RANGE) == [(linked.id, job.job_id, retry_at)]

    def test_a_failed_publish_keeps_the_sync_waiting(self, provider, linked, states, durable, monkeypatch):
        def refuse(*_args, **_kwargs):
            raise OperationalError("INSERT", {}, Exception("database down"))

        monkeypatch.setattr(event_publishers, "publish_sync_requested", refuse)
        job, retry_at = self._deferred(states, linked)

        assert sync_service.redispatch_deferred(states, platform_clock()) == 0

        assert states.list_deferred(RANGE) == [(linked.id, job.job_id, retry_at)]


class _WaitProbePool(DrainedPool):
    """A pool that records how many database connections are checked out when a submitter starts to wait."""

    checked_out: int | None = None

    def submit_waiting(self, wait_seconds, run, /, *args, **kwargs):
        self.checked_out = core_database.engine.pool.checkedout()
        return super().submit_waiting(wait_seconds, run, *args, **kwargs)


class _FirstSubmitFails(DrainedPool):
    """A pool that refuses its first job with a bug-like error and accepts the rest."""

    refused = False

    def submit_waiting(self, wait_seconds, run, /, *args, **kwargs):
        if not self.refused:
            self.refused = True
            raise RuntimeError("cannot schedule")
        return super().submit_waiting(wait_seconds, run, *args, **kwargs)


class TestRecentPull:
    def test_every_linked_user_is_queued_in_pages_for_the_providers_recent_days(
        self, linked, make_linked, states, durable, monkeypatch
    ):
        monkeypatch.setattr(sync_service, "_USERS_PAGE_SIZE", 2)
        users = [linked, make_linked(), make_linked()]

        sync_service.sync_recent(states)

        assert sorted(event.payload["user_id"] for event in durable) == sorted(str(user.id) for user in users)
        window = ((_today() - timedelta(days=2)).isoformat(), _today().isoformat())
        assert {(event.payload["start_date"], event.payload["end_date"]) for event in durable} == {window}
        assert {(event.source, event.payload["recent"]) for event in durable} == {
            (constants.SYNC_SOURCE_SCHEDULER, True)
        }

    def test_a_pending_pull_is_skipped_and_a_running_range_holds_nothing_back(
        self, linked, make_linked, states, durable
    ):
        ranged = make_linked()
        states.begin(linked.id, RECENT, conflict="busy")
        _range_job(states, ranged)

        sync_service.sync_recent(states)

        assert [event.payload["user_id"] for event in durable] == [str(ranged.id)]
        assert states.get(ranged.id, RECENT).start_date is None
        assert states.get(ranged.id, RANGE).status == Status.QUEUED

    def test_no_connection_is_held_while_waiting_for_a_pool_slot(self, linked, states, monkeypatch):
        pool = _WaitProbePool()
        monkeypatch.setattr(sync_service, "_sync_pool", pool)

        sync_service.sync_recent(states)
        pool.drain()
        pool.shutdown(wait=True)

        assert pool.checked_out == 0

    def test_a_pool_that_stays_full_ends_the_pass(self, linked, make_linked, states, held_pool, monkeypatch):
        monkeypatch.setattr(constants, "SCHEDULED_SLOT_WAIT_SECONDS", 0.01)
        monkeypatch.setattr(sync_service, "_sync_pool", held_pool.with_held_worker(1))
        first, second = sorted([linked, make_linked()], key=lambda user: user.id)

        sync_service.sync_recent(states)

        assert states.get(first.id, RECENT).status == Status.FAILED
        assert states.get(second.id, RECENT) is None

    def test_a_user_waits_for_a_slot_to_free_instead_of_being_skipped(self, linked, states, held_pool, monkeypatch):
        pool = held_pool.with_held_worker(1)
        monkeypatch.setattr(sync_service, "_sync_pool", pool)
        threading.Timer(0.05, held_pool.release.set).start()

        sync_service.sync_recent(states)
        pool.drain()

        assert states.get(linked.id, RECENT).status == Status.SUCCEEDED

    def test_one_user_failing_does_not_stop_the_rest(self, linked, make_linked, states, monkeypatch, caplog):
        pool = _FirstSubmitFails()
        monkeypatch.setattr(sync_service, "_sync_pool", pool)
        first, second = sorted([linked, make_linked()], key=lambda user: user.id)

        sync_service.sync_recent(states)
        pool.drain()
        pool.shutdown(wait=True)

        assert states.get(first.id, RECENT).status == Status.FAILED
        assert states.get(second.id, RECENT).status == Status.SUCCEEDED
        assert "Error queueing a user's recent health pull" in caplog.text

    def test_one_provider_failing_does_not_stop_the_rest(self, provider, linked, states, durable, monkeypatch, caplog):
        def unreadable(after_id, limit):
            raise OperationalError("select", {}, Exception("gone"))

        working = dict(health_ingestion_provider_registry._providers)
        broken = dataclasses.replace(working[PROVIDER], name="broken", linked_user_ids=unreadable)
        monkeypatch.setattr(health_ingestion_provider_registry, "_providers", {"broken": broken, **working})

        sync_service.sync_recent(states)

        assert [event.payload["user_id"] for event in durable] == [str(linked.id)]
        assert "Error reading the users linked to a health provider" in caplog.text
