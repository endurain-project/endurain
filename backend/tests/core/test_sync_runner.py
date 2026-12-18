"""Tests for the shared state machine of a queued provider sync."""

import time
import uuid
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import ClassVar

import pytest
from jasil.event_versioning import VersionedPayload
from jasil.events import Event
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import StateBackendUnavailableError

import core.attempt_state as core_attempt_state
import core.config as core_config
import core.exceptions as core_exceptions
import core.job_status as core_job_status
import core.provider_rate_limit as core_provider_rate_limit
import core.sync_runner as core_sync_runner
from tests._helpers.clock import memory_state, platform_clock

Status = core_job_status.JobState

MOCK_USER_ID = uuid.UUID("00000000-0000-4000-8000-0000000000c1")


class Calls:
    """A callable that records its arguments and optionally fails."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple] = []
        self.error = error

    def __call__(self, *args):
        self.calls.append(args)
        if self.error is not None:
            raise self.error


class _Kinds(StrEnum):
    GEAR = "gear"


@pytest.fixture
def memory():
    return memory_state()


@pytest.fixture
def states(memory):
    return core_attempt_state.SyncStateStore(memory, "feature", 60, job_kind=lambda kind: f"feature_{kind}")


def _begin(states):
    return states.begin(MOCK_USER_ID, _Kinds.GEAR, conflict="busy")


def _is_claimed(states) -> bool:
    try:
        _begin(states)
    except core_exceptions.JobAlreadyRunningError:
        return True
    return False


Outcome = core_sync_runner.SyncOutcome

_RETRY_AT = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
_DEFERRED_INDEX = "endurain:feature:sync_deferred:gear"


def _rate_limited(retry_at: datetime | None = _RETRY_AT) -> core_exceptions.TooManyRequestsError:
    return core_exceptions.TooManyRequestsError(
        "limited", scope=core_exceptions.TooManyRequestsScope.PROVIDER, retry_at=retry_at
    )


def _raise(error: Exception):
    def work():
        raise error

    return work


class TestRunRecorded:
    @pytest.mark.parametrize(
        ("outcome", "status"), [(Outcome.SYNCED, Status.SUCCEEDED), (Outcome.NOTHING, Status.FAILED)]
    )
    def test_a_finished_sync_is_recorded_by_its_outcome_and_frees_the_claim(self, states, outcome, status):
        job = _begin(states)

        result = core_sync_runner.run_recorded(
            states, MOCK_USER_ID, _Kinds.GEAR, job.id, lambda: outcome, will_retry=False
        )

        assert result is outcome
        assert states.get(MOCK_USER_ID, _Kinds.GEAR).status == status
        assert not _is_claimed(states)

    def test_a_sync_with_more_left_stays_running_and_claimed(self, states):
        job = _begin(states)

        result = core_sync_runner.run_recorded(
            states, MOCK_USER_ID, _Kinds.GEAR, job.id, lambda: Outcome.MORE_LEFT, will_retry=True
        )

        assert result is Outcome.MORE_LEFT
        assert states.get(MOCK_USER_ID, _Kinds.GEAR).status == Status.RUNNING
        assert _is_claimed(states)

    def test_the_sync_is_running_while_the_work_runs(self, states):
        job = _begin(states)
        seen = []

        core_sync_runner.run_recorded(
            states,
            MOCK_USER_ID,
            _Kinds.GEAR,
            job.id,
            lambda: seen.append(states.get(MOCK_USER_ID, _Kinds.GEAR).status) or Outcome.SYNCED,
            will_retry=False,
        )

        assert seen == [Status.RUNNING]

    def test_a_sync_whose_state_expired_still_runs(self, states):
        ran = []

        result = core_sync_runner.run_recorded(
            states, MOCK_USER_ID, _Kinds.GEAR, uuid.uuid4(), lambda: ran.append(True) or Outcome.SYNCED, will_retry=True
        )

        assert result is Outcome.SYNCED
        assert ran == [True]
        assert states.get(MOCK_USER_ID, _Kinds.GEAR) is None

    def test_a_sync_whose_job_a_newer_one_replaced_does_not_run(self, states, memory):
        old = _begin(states)
        memory.delete(f"endurain:feature:sync:claim:{MOCK_USER_ID}:gear")
        new = _begin(states)
        work = Calls()

        core_sync_runner.run_recorded(states, MOCK_USER_ID, _Kinds.GEAR, old.id, work, will_retry=False)

        assert work.calls == []
        assert states.read_job(new)[1].status == Status.QUEUED
        assert _is_claimed(states)

    def test_a_refusal_is_recorded_as_failed_and_not_raised(self, states, memory):
        job = _begin(states)

        result = core_sync_runner.run_recorded(
            states,
            MOCK_USER_ID,
            _Kinds.GEAR,
            job.id,
            _raise(_rate_limited()),
            will_retry=True,
            refusals=(core_exceptions.TooManyRequestsError,),
        )

        assert result is None
        assert states.get(MOCK_USER_ID, _Kinds.GEAR).status == Status.FAILED
        assert deferred_entries(memory) == []

    def test_a_failure_a_worker_will_retry_stays_queued_and_raises(self, states):
        job = _begin(states)

        with pytest.raises(RuntimeError):
            core_sync_runner.run_recorded(
                states, MOCK_USER_ID, _Kinds.GEAR, job.id, _raise(RuntimeError("boom")), will_retry=True
            )

        assert states.get(MOCK_USER_ID, _Kinds.GEAR).status == Status.QUEUED
        assert _is_claimed(states)

    def test_a_failure_nothing_retries_is_failed_and_raises(self, states):
        job = _begin(states)

        with pytest.raises(RuntimeError):
            core_sync_runner.run_recorded(
                states, MOCK_USER_ID, _Kinds.GEAR, job.id, _raise(RuntimeError("boom")), will_retry=False
            )

        assert states.get(MOCK_USER_ID, _Kinds.GEAR).status == Status.FAILED
        assert not _is_claimed(states)


def deferred_entries(memory) -> list[tuple[str, float]]:
    """The entries of the deferral index of the tests' sync kind."""
    return memory.index_range(_DEFERRED_INDEX, limit=100)


class TestDeferral:
    @staticmethod
    def _run(states, job, error, *, max_deferrals=3):
        return core_sync_runner.run_recorded(
            states,
            MOCK_USER_ID,
            _Kinds.GEAR,
            job.id,
            _raise(error),
            will_retry=True,
            refusals=(core_exceptions.TooManyRequestsError,),
            defers=(core_exceptions.TooManyRequestsError,),
            max_deferrals_without_progress=max_deferrals,
        )

    def test_a_rate_limit_defers_the_sync_until_it_clears_without_raising(self, states, memory):
        job = _begin(states)

        result = self._run(states, job, _rate_limited())

        assert result is None
        state = states.get(MOCK_USER_ID, _Kinds.GEAR)
        assert (state.status, state.retry_at, state.deferrals_without_progress) == (Status.QUEUED, _RETRY_AT, 1)
        assert _is_claimed(states)
        assert deferred_entries(memory) == [(f"{MOCK_USER_ID}|{job.id}", _RETRY_AT.timestamp())]

    def test_a_limit_that_names_no_end_waits_the_unreadable_expiry_on_the_platform_clock(self, states):
        job = _begin(states)

        self._run(states, job, _rate_limited(retry_at=None))

        assert states.get(MOCK_USER_ID, _Kinds.GEAR).retry_at == platform_clock().now() + timedelta(
            seconds=core_provider_rate_limit.UNREADABLE_EXPIRY_SECONDS
        )

    def test_a_sync_deferred_too_often_without_progress_fails_and_frees_its_claim(self, states, memory):
        job = _begin(states)
        for _ in range(2):
            self._run(states, job, _rate_limited(), max_deferrals=2)
        states.remove_deferred(MOCK_USER_ID, _Kinds.GEAR, job_id=job.id)

        result = self._run(states, job, _rate_limited(), max_deferrals=2)

        assert result is None
        state = states.get(MOCK_USER_ID, _Kinds.GEAR)
        assert (state.status, state.error_code, state.retry_at) == (Status.FAILED, "too_many_requests", None)
        assert not _is_claimed(states)
        assert deferred_entries(memory) == []

    def test_a_deferral_that_cannot_be_written_raises(self, states, memory):
        job = _begin(states)

        def down(*args, **kwargs):
            raise StateBackendUnavailableError("down")

        memory.index_add = down

        with pytest.raises(core_attempt_state.StateUnavailableError):
            self._run(states, job, _rate_limited())

    def test_other_errors_are_not_deferred(self, states, memory):
        job = _begin(states)

        with pytest.raises(RuntimeError):
            self._run(states, job, RuntimeError("boom"))

        assert states.get(MOCK_USER_ID, _Kinds.GEAR).retry_at is None
        assert deferred_entries(memory) == []


class TestOnFinished:
    """``on_finished`` is called once per final state, with that state and its error code, and never otherwise."""

    @staticmethod
    def _run(states, job, work, *, will_retry=False, on_finished, max_deferrals=0, refusals=(), defers=()):
        return core_sync_runner.run_recorded(
            states,
            MOCK_USER_ID,
            _Kinds.GEAR,
            job.id,
            work,
            will_retry=will_retry,
            refusals=refusals,
            defers=defers,
            max_deferrals_without_progress=max_deferrals,
            on_finished=on_finished,
        )

    @pytest.mark.parametrize(
        ("outcome", "status"), [(Outcome.SYNCED, Status.SUCCEEDED), (Outcome.NOTHING, Status.FAILED)]
    )
    def test_a_sync_that_ran_to_its_end_reports_its_final_state(self, states, outcome, status):
        job, finished = _begin(states), Calls()

        self._run(states, job, lambda: outcome, on_finished=finished)

        assert finished.calls == [(status, None)]

    def test_it_is_called_after_the_final_state_is_recorded(self, states):
        job, seen = _begin(states), []

        self._run(
            states,
            job,
            lambda: Outcome.SYNCED,
            on_finished=lambda status, error_code: seen.append(states.get(MOCK_USER_ID, _Kinds.GEAR).status),
        )

        assert seen == [Status.SUCCEEDED]

    def test_a_pass_with_more_left_is_not_final(self, states):
        job, finished = _begin(states), Calls()

        self._run(states, job, lambda: Outcome.MORE_LEFT, will_retry=True, on_finished=finished)

        assert finished.calls == []

    def test_a_refusal_reports_failed(self, states):
        job, finished = _begin(states), Calls()

        self._run(
            states,
            job,
            _raise(_rate_limited()),
            on_finished=finished,
            refusals=(core_exceptions.TooManyRequestsError,),
        )

        assert finished.calls == [(Status.FAILED, None)]

    def test_a_deferral_is_not_final(self, states):
        job, finished = _begin(states), Calls()

        self._run(
            states,
            job,
            _raise(_rate_limited()),
            will_retry=True,
            on_finished=finished,
            max_deferrals=3,
            defers=(core_exceptions.TooManyRequestsError,),
        )

        assert finished.calls == []

    def test_the_give_up_after_too_many_deferrals_reports_its_error_code(self, states):
        job, finished = _begin(states), Calls()
        for _ in range(2):
            self._run(
                states,
                job,
                _raise(_rate_limited()),
                will_retry=True,
                on_finished=Calls(),
                max_deferrals=2,
                defers=(core_exceptions.TooManyRequestsError,),
            )

        self._run(
            states,
            job,
            _raise(_rate_limited()),
            will_retry=True,
            on_finished=finished,
            max_deferrals=2,
            defers=(core_exceptions.TooManyRequestsError,),
        )

        assert finished.calls == [(Status.FAILED, "too_many_requests")]

    def test_a_failure_nothing_retries_reports_failed_and_still_raises(self, states):
        job, finished = _begin(states), Calls()

        with pytest.raises(RuntimeError):
            self._run(states, job, _raise(RuntimeError("boom")), on_finished=finished)

        assert finished.calls == [(Status.FAILED, None)]

    def test_a_failure_a_worker_will_retry_is_not_final(self, states):
        job, finished = _begin(states), Calls()

        with pytest.raises(RuntimeError):
            self._run(states, job, _raise(RuntimeError("boom")), will_retry=True, on_finished=finished)

        assert finished.calls == []

    def test_a_sync_a_newer_one_replaced_reports_nothing(self, states, memory):
        old = _begin(states)
        memory.delete(f"endurain:feature:sync:claim:{MOCK_USER_ID}:gear")
        _begin(states)
        finished = Calls()

        result = core_sync_runner.run_recorded(
            states,
            MOCK_USER_ID,
            _Kinds.GEAR,
            old.id,
            lambda: Outcome.SYNCED,
            will_retry=False,
            on_finished=finished,
        )

        assert result is None
        assert finished.calls == []

    def test_a_dead_lettered_sync_reports_failed_once_however_often_it_is_closed(self, states):
        job, finished = _begin(states), Calls()

        for _ in range(2):
            core_sync_runner.close_dead_lettered(
                states, MOCK_USER_ID, _Kinds.GEAR, job.id, "Provider", on_finished=finished
            )

        assert finished.calls == [(Status.FAILED, None)]

    def test_a_dead_letter_that_finds_the_sync_finished_reports_nothing(self, states):
        job, finished = _begin(states), Calls()
        self._run(states, job, lambda: Outcome.SYNCED, on_finished=Calls())

        core_sync_runner.close_dead_lettered(
            states, MOCK_USER_ID, _Kinds.GEAR, job.id, "Provider", on_finished=finished
        )

        assert finished.calls == []


class TestStartClaimed:
    def test_a_claimed_start_runs_and_returns_the_job(self, states):
        start, release = Calls(), Calls()

        job = core_sync_runner.start_claimed(lambda: _begin(states), start, release)

        assert job.kind == "feature_gear"
        assert start.calls == [(job,)]
        assert release.calls == []

    def test_a_held_claim_is_a_conflict_and_nothing_starts(self, states):
        running = _begin(states)
        start = Calls()

        with pytest.raises(core_exceptions.JobAlreadyRunningError, match="busy") as refused:
            core_sync_runner.start_claimed(lambda: _begin(states), start, Calls())

        assert start.calls == []
        assert refused.value.job_id == running.id

    def test_a_start_that_fails_releases_the_claim(self, states):
        release = Calls()

        with pytest.raises(RuntimeError):
            core_sync_runner.start_claimed(lambda: _begin(states), Calls(RuntimeError("boom")), release)

        assert [call[0].kind for call in release.calls] == ["feature_gear"]


class TestQueueSync:
    def test_a_durable_sync_is_published(self, states):
        publish, submit = Calls(), Calls()

        job = core_sync_runner.queue_sync(
            states, MOCK_USER_ID, _Kinds.GEAR, "Provider", durable=True, publish=publish, submit=submit
        )

        assert publish.calls == [(job,)]
        assert submit.calls == []
        assert states.get(MOCK_USER_ID, _Kinds.GEAR).status == Status.QUEUED
        assert job.owner_id == MOCK_USER_ID

    def test_a_ranged_sync_begins_with_its_range(self, states):
        core_sync_runner.queue_sync(
            states,
            MOCK_USER_ID,
            _Kinds.GEAR,
            "Provider",
            durable=True,
            publish=Calls(),
            submit=Calls(),
            start_date=date(2026, 1, 1),
            end_date=date(2026, 2, 1),
        )

        state = states.get(MOCK_USER_ID, _Kinds.GEAR)
        assert (state.start_date, state.end_date, state.cursor) == (date(2026, 1, 1), date(2026, 2, 1), None)

    def test_a_local_sync_is_submitted_to_the_pool(self, states):
        publish, submit = Calls(), Calls()

        job = core_sync_runner.queue_sync(
            states, MOCK_USER_ID, _Kinds.GEAR, "Provider", durable=False, publish=publish, submit=submit
        )

        assert submit.calls == [(job,)]
        assert publish.calls == []

    def test_a_pending_sync_is_a_conflict_naming_it(self, states):
        running = _begin(states)

        with pytest.raises(
            core_exceptions.JobAlreadyRunningError, match="Provider gear sync is already in progress"
        ) as refused:
            core_sync_runner.queue_sync(
                states, MOCK_USER_ID, _Kinds.GEAR, "Provider", durable=True, publish=Calls(), submit=Calls()
            )

        assert refused.value.job_id == running.id

    def test_a_failure_to_queue_frees_the_claim(self, states):
        with pytest.raises(RuntimeError):
            core_sync_runner.queue_sync(
                states,
                MOCK_USER_ID,
                _Kinds.GEAR,
                "Provider",
                durable=True,
                publish=Calls(RuntimeError("boom")),
                submit=Calls(),
            )

        assert states.get(MOCK_USER_ID, _Kinds.GEAR).status == Status.FAILED
        assert not _is_claimed(states)


class TestStatusAndDeadLetter:
    def test_a_dead_lettered_sync_is_failed_and_its_claim_freed(self, states):
        job = _begin(states)

        core_sync_runner.close_dead_lettered(states, MOCK_USER_ID, _Kinds.GEAR, job.id, "Provider")

        assert states.get(MOCK_USER_ID, _Kinds.GEAR).status == Status.FAILED
        assert not _is_claimed(states)


class _Payload(VersionedPayload):
    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID


def _event(retry_count: int) -> Event:
    return Event(
        event_id="evt-1",
        event_type="feature.sync_requested",
        source="test",
        timestamp="2026-10-31T00:00:00+00:00",
        payload={"user_id": str(MOCK_USER_ID)},
        retry_count=retry_count,
        max_attempts=3,
    )


class TestRegisterSyncJob:
    @pytest.fixture
    def handlers(self):
        run, close = Calls(), Calls()
        registry = JobHandlerRegistry()
        core_sync_runner.register_sync_job(
            registry, "feature.sync_requested", "feature.sync", _Payload, run=run, close=close
        )
        return registry, run, close

    @pytest.mark.parametrize(("retry_count", "will_retry"), [(1, True), (2, True), (3, False)])
    def test_the_job_asks_for_a_retry_only_while_attempts_remain(self, handlers, retry_count, will_retry):
        registry, run, _close = handlers

        registry.get("feature.sync")(_event(retry_count))

        assert run.calls == [(_Payload(user_id=MOCK_USER_ID), will_retry)]

    def test_a_dead_lettered_job_closes_its_sync(self, handlers):
        registry, _run, close = handlers

        registry.dead_letter_callback("feature.sync")(_event(3), "lease expired")

        assert close.calls == [(_Payload(user_id=MOCK_USER_ID),)]


class TestPassDeadline:
    def test_a_pass_ends_one_pass_budget_from_now(self, monkeypatch):
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 60.0)
        before = time.monotonic()

        deadline = core_sync_runner.pass_deadline()

        assert before + 60.0 <= deadline <= time.monotonic() + 60.0
