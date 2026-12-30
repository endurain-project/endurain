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
from sqlalchemy.exc import OperationalError

import core.attempt_state as core_attempt_state
import core.config as core_config
import core.exceptions as core_exceptions
import core.job_status as core_job_status
import core.local_pool as core_local_pool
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
    RANGE = "range"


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

    @pytest.mark.parametrize(
        ("outcome", "status"), [(Outcome.SYNCED, Status.SUCCEEDED), (Outcome.NOTHING, Status.FAILED)]
    )
    def test_a_job_delivered_again_after_it_finished_does_not_run_again(self, states, outcome, status):
        job = _begin(states)
        core_sync_runner.run_recorded(states, MOCK_USER_ID, _Kinds.GEAR, job.id, lambda: outcome, will_retry=True)
        work, on_finished = Calls(), Calls()

        result = core_sync_runner.run_recorded(
            states, MOCK_USER_ID, _Kinds.GEAR, job.id, work, will_retry=True, on_finished=on_finished
        )

        assert result is None
        assert (work.calls, on_finished.calls) == ([], [])
        assert states.get(MOCK_USER_ID, _Kinds.GEAR).status == status
        assert not _is_claimed(states)

    def test_a_sync_whose_job_a_newer_one_replaced_does_not_run(self, states, memory):
        old = _begin(states)
        memory.delete(f"endurain:feature:sync:claim:{MOCK_USER_ID}:gear")
        new = _begin(states)
        work = Calls()

        core_sync_runner.run_recorded(states, MOCK_USER_ID, _Kinds.GEAR, old.id, work, will_retry=False)

        assert work.calls == []
        assert states.read_job(new)[1].status == Status.QUEUED
        assert _is_claimed(states)

    @pytest.mark.parametrize("superseded", [False, True])
    def test_a_sync_called_off_while_it_runs_stops_and_leaves_what_ended_it_alone(self, states, superseded):
        job = _begin(states)
        reported = Calls()

        def work():
            core_sync_runner.ensure_not_over(states, MOCK_USER_ID, _Kinds.GEAR, job.id)
            states.close_pending(MOCK_USER_ID, _Kinds.GEAR, job_id=job.id)
            if superseded:
                _begin(states)
            core_sync_runner.ensure_not_over(states, MOCK_USER_ID, _Kinds.GEAR, job.id)
            pytest.fail("the pass went on")

        outcome = core_sync_runner.run_recorded(
            states, MOCK_USER_ID, _Kinds.GEAR, job.id, work, will_retry=True, on_finished=reported
        )

        assert (outcome, reported.calls) == (None, [])
        assert states.get(MOCK_USER_ID, _Kinds.GEAR).status is (Status.QUEUED if superseded else Status.FAILED)

    def test_a_pass_whose_state_expired_goes_on(self, states):
        core_sync_runner.ensure_not_over(states, MOCK_USER_ID, _Kinds.GEAR, uuid.uuid4())

    def test_a_start_that_cannot_take_the_sync_off_the_deferred_list_raises_before_the_work(self, states, memory):
        job = _begin(states)
        work = Calls()

        def down(*_args, **_kwargs):
            raise StateBackendUnavailableError("down")

        memory.index_remove = down

        with pytest.raises(core_attempt_state.StateUnavailableError):
            core_sync_runner.run_recorded(states, MOCK_USER_ID, _Kinds.GEAR, job.id, work, will_retry=True)

        assert work.calls == []
        assert states.get(MOCK_USER_ID, _Kinds.GEAR).status == Status.RUNNING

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
    def _run(states, job, error):
        return core_sync_runner.run_recorded(
            states,
            MOCK_USER_ID,
            _Kinds.GEAR,
            job.id,
            _raise(error),
            will_retry=True,
            refusals=(core_exceptions.TooManyRequestsError,),
            defers=(core_exceptions.TooManyRequestsError,),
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

    def test_a_sync_deferred_too_often_without_progress_fails_and_frees_its_claim(self, states, memory, monkeypatch):
        monkeypatch.setattr(core_sync_runner, "MAX_DEFERRALS_WITHOUT_PROGRESS", 2)
        job = _begin(states)
        for _ in range(2):
            self._run(states, job, _rate_limited())
        states.remove_deferred(MOCK_USER_ID, _Kinds.GEAR, job_id=job.id)

        result = self._run(states, job, _rate_limited())

        assert result is None
        state = states.get(MOCK_USER_ID, _Kinds.GEAR)
        assert (state.status, state.error_code, state.retry_at) == (Status.FAILED, "too_many_requests", None)
        assert not _is_claimed(states)
        assert deferred_entries(memory) == []

    def test_a_deferral_past_the_states_lifetime_is_still_listed_when_it_is_due(self, states, memory):
        retry_at = platform_clock().now() + timedelta(hours=1)
        job = _begin(states)

        self._run(states, job, _rate_limited(retry_at))
        platform_clock().advance(3600)

        assert deferred_entries(memory) == [(f"{MOCK_USER_ID}|{job.id}", retry_at.timestamp())]
        assert states.get(MOCK_USER_ID, _Kinds.GEAR).status == Status.QUEUED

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
    def _run(states, job, work, *, will_retry=False, on_finished, refusals=(), defers=()):
        return core_sync_runner.run_recorded(
            states,
            MOCK_USER_ID,
            _Kinds.GEAR,
            job.id,
            work,
            will_retry=will_retry,
            refusals=refusals,
            defers=defers,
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
            defers=(core_exceptions.TooManyRequestsError,),
        )

        assert finished.calls == []

    def test_the_give_up_after_too_many_deferrals_reports_its_error_code(self, states, monkeypatch):
        monkeypatch.setattr(core_sync_runner, "MAX_DEFERRALS_WITHOUT_PROGRESS", 2)
        job, finished = _begin(states), Calls()
        for _ in range(2):
            self._run(
                states,
                job,
                _raise(_rate_limited()),
                will_retry=True,
                on_finished=Calls(),
                defers=(core_exceptions.TooManyRequestsError,),
            )

        self._run(
            states,
            job,
            _raise(_rate_limited()),
            will_retry=True,
            on_finished=finished,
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


class TestHandOverNextPass:
    def test_the_next_pass_waits_queued_for_the_redispatch_due_now_with_no_wait_shown_or_counted(self, states):
        job = _ranged(states)
        states.set_status(MOCK_USER_ID, _Kinds.RANGE, Status.RUNNING, job_id=job.id, cursor=_CURSOR)

        core_sync_runner.hand_over_next_pass(states, MOCK_USER_ID, _Kinds.RANGE, job.id)

        state = states.get(MOCK_USER_ID, _Kinds.RANGE)
        assert (state.status, state.retry_at, state.cursor, state.deferrals_without_progress) == (
            Status.QUEUED,
            None,
            _CURSOR,
            0,
        )
        assert states.list_deferred(_Kinds.RANGE) == [(MOCK_USER_ID, job.id, platform_clock().now())]
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            _ranged(states)


class TestPassDeadline:
    def test_a_pass_ends_one_pass_budget_from_now(self, monkeypatch):
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 60.0)
        before = time.monotonic()

        deadline = core_sync_runner.pass_deadline()

        assert before + 60.0 <= deadline <= time.monotonic() + 60.0


class TestGiveUp:
    def test_the_shared_limit_is_twelve_deferrals(self):
        assert core_sync_runner.MAX_DEFERRALS_WITHOUT_PROGRESS == 12

    @pytest.mark.parametrize(("deferrals", "expected"), [(0, False), (11, False), (12, True), (13, True)])
    def test_deferrals_are_exhausted_at_the_limit_and_not_before(self, deferrals, expected):
        assert core_sync_runner.deferrals_exhausted(deferrals) is expected


_FIRST_DAY = date(2026, 1, 1)
_LAST_DAY = date(2026, 3, 1)
_CURSOR = date(2026, 1, 31)


def _ranged(states):
    return states.begin(MOCK_USER_ID, _Kinds.RANGE, conflict="busy", start_date=_FIRST_DAY, end_date=_LAST_DAY)


def _pass(states, job_id, run, kind=_Kinds.RANGE):
    """One pass of a sync queued with the range ``_ranged`` begins."""
    return core_sync_runner.ranged_pass(
        states, MOCK_USER_ID, kind, job_id, run, start_date=_FIRST_DAY, end_date=_LAST_DAY
    )


class TestRangedPass:
    def test_a_first_pass_runs_from_the_start_of_the_range(self, states):
        job = _ranged(states)
        seen = []

        def run(first_day, last_day, on_chunk):
            seen.append((first_day, last_day))
            return Outcome.SYNCED

        result = _pass(states, job.id, run)

        assert result is Outcome.SYNCED
        assert seen == [(_FIRST_DAY, _LAST_DAY)]

    def test_a_later_pass_resumes_at_the_cursor(self, states):
        job = _ranged(states)
        states.set_status(MOCK_USER_ID, _Kinds.RANGE, Status.RUNNING, job_id=job.id, cursor=_CURSOR)
        seen = []

        def run(first_day, last_day, on_chunk):
            seen.append(first_day)
            return Outcome.SYNCED

        _pass(states, job.id, run)

        assert seen == [_CURSOR]

    def test_each_checkpoint_records_the_cursor_and_keeps_the_sync_running_and_claimed(self, states):
        job = _ranged(states)

        def run(first_day, last_day, on_chunk):
            on_chunk(_CURSOR, False)
            return Outcome.MORE_LEFT

        _pass(states, job.id, run)

        state = states.get(MOCK_USER_ID, _Kinds.RANGE)
        assert (state.status, state.cursor) == (Status.RUNNING, _CURSOR)
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            states.begin(MOCK_USER_ID, _Kinds.RANGE, conflict="busy")

    def test_a_checkpoint_that_moves_the_cursor_restarts_the_deferral_count(self, states):
        job = _ranged(states)
        states.defer(MOCK_USER_ID, _Kinds.RANGE, job_id=job.id, retry_at=_RETRY_AT, now=platform_clock().now())

        def run(first_day, last_day, on_chunk):
            on_chunk(_CURSOR, False)
            return Outcome.MORE_LEFT

        _pass(states, job.id, run)

        assert states.get(MOCK_USER_ID, _Kinds.RANGE).deferrals_without_progress == 0

    def test_a_rate_limit_propagates_with_the_last_checkpoint_kept(self, states):
        job = _ranged(states)

        def run(first_day, last_day, on_chunk):
            on_chunk(_CURSOR, False)
            raise _rate_limited()

        with pytest.raises(core_exceptions.TooManyRequestsError):
            _pass(states, job.id, run)

        assert states.get(MOCK_USER_ID, _Kinds.RANGE).cursor == _CURSOR

    def test_a_sync_without_a_range_does_nothing(self, states):
        job, run = _begin(states), Calls()

        result = _pass(states, job.id, run, _Kinds.GEAR)

        assert result is Outcome.NOTHING
        assert run.calls == []

    def test_a_sync_whose_state_expired_takes_its_claim_back_and_restarts_at_its_first_day(self, states):
        job_id = uuid.uuid4()
        seen = []

        def run(first_day, last_day, on_chunk):
            seen.append((first_day, last_day, states.get(MOCK_USER_ID, _Kinds.RANGE, job_id=job_id).status))
            on_chunk(_CURSOR, False)
            return Outcome.MORE_LEFT

        result = _pass(states, job_id, run)

        assert result is Outcome.MORE_LEFT
        assert seen == [(_FIRST_DAY, _LAST_DAY, Status.RUNNING)]
        state = states.get(MOCK_USER_ID, _Kinds.RANGE, job_id=job_id)
        assert (state.start_date, state.end_date, state.cursor) == (_FIRST_DAY, _LAST_DAY, _CURSOR)
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            _ranged(states)

    def test_a_sync_whose_state_expired_while_another_holds_the_claim_does_nothing(self, states, memory):
        other = _ranged(states)
        memory.delete(core_attempt_state.key("feature", "sync:state", f"{MOCK_USER_ID}:range"))
        run = Calls()

        result = _pass(states, uuid.uuid4(), run)

        assert result is Outcome.NOTHING
        assert run.calls == []
        assert (
            memory.get(core_attempt_state.key("feature", "sync:claim", f"{MOCK_USER_ID}:range"))
            == str(other.id).encode()
        )

    def test_a_restored_sync_records_its_end_and_reports_it_with_its_range(self, states):
        job_id = uuid.uuid4()
        reported = []

        def on_finished(status, error_code):
            state = states.get(MOCK_USER_ID, _Kinds.RANGE, job_id=job_id)
            reported.append((status, state.start_date, state.end_date))

        outcome = core_sync_runner.run_recorded(
            states,
            MOCK_USER_ID,
            _Kinds.RANGE,
            job_id,
            lambda: _pass(states, job_id, lambda first_day, last_day, on_chunk: Outcome.SYNCED),
            will_retry=True,
            on_finished=on_finished,
        )

        assert outcome is Outcome.SYNCED
        assert reported == [(Status.SUCCEEDED, _FIRST_DAY, _LAST_DAY)]
        assert not _is_claimed(states)


def _deferred(states, *, due_in=timedelta(seconds=-1), ranged=True):
    if ranged:
        job = _ranged(states)
        states.set_status(MOCK_USER_ID, _Kinds.RANGE, Status.RUNNING, job_id=job.id, cursor=_CURSOR)
    else:
        job = states.begin(MOCK_USER_ID, _Kinds.RANGE, conflict="busy")
    retry_at = platform_clock().now() + due_in
    states.defer(MOCK_USER_ID, _Kinds.RANGE, job_id=job.id, retry_at=retry_at, now=platform_clock().now())
    return job, retry_at


def _redispatch(states, requeue, *, ranged=True):
    return core_sync_runner.redispatch_deferred(
        states, _Kinds.RANGE, "Provider", platform_clock().now(), requeue, ranged=ranged
    )


class TestRedispatchDeferred:
    def test_a_due_sync_is_queued_again_once_from_its_state_and_leaves_the_list(self, states):
        job, _retry_at = _deferred(states)
        requeue = Calls()

        first = _redispatch(states, requeue)
        second = _redispatch(states, requeue)

        assert (first, second) == (1, 0)
        assert requeue.calls[0][:2] == (MOCK_USER_ID, job.id)
        assert requeue.calls[0][2].cursor == _CURSOR
        state = states.get(MOCK_USER_ID, _Kinds.RANGE)
        assert (state.status, state.retry_at, state.cursor, state.deferrals_without_progress) == (
            Status.QUEUED,
            None,
            _CURSOR,
            1,
        )
        assert states.list_deferred(_Kinds.RANGE) == []

    def test_a_sync_that_is_deferred_again_while_it_is_queued_again_stays_listed(self, states):
        job, _retry_at = _deferred(states)
        later = platform_clock().now() + timedelta(minutes=15)

        def requeue_meeting_the_limit_again(user_id, job_id, _state):
            # A worker takes the sync at once and meets the limit again before the redispatch moves on.
            states.defer(user_id, _Kinds.RANGE, job_id=job_id, retry_at=later, now=platform_clock().now())

        assert _redispatch(states, requeue_meeting_the_limit_again) == 1

        assert states.list_deferred(_Kinds.RANGE) == [(MOCK_USER_ID, job.id, later)]
        assert states.get(MOCK_USER_ID, _Kinds.RANGE).retry_at == later

    def test_a_sync_queued_again_is_announced_so_its_client_drops_the_wait_at_once(self, memory):
        announced = Calls()
        states = core_attempt_state.SyncStateStore(
            memory, "feature", 60, job_kind=lambda kind: f"feature_{kind}", announce=announced
        )
        job, _retry_at = _deferred(states)
        announced.calls.clear()

        assert _redispatch(states, Calls()) == 1

        assert [told.id for (told,) in announced.calls] == [job.id]
        assert states.get(MOCK_USER_ID, _Kinds.RANGE).retry_at is None

    def test_a_sync_not_yet_due_is_left_waiting(self, states):
        job, retry_at = _deferred(states, due_in=timedelta(minutes=10))
        requeue = Calls()

        assert _redispatch(states, requeue) == 0

        assert requeue.calls == []
        assert states.get(MOCK_USER_ID, _Kinds.RANGE).retry_at == retry_at
        assert states.list_deferred(_Kinds.RANGE) == [(MOCK_USER_ID, job.id, retry_at)]

    @pytest.mark.parametrize(
        "error", [core_local_pool.PoolFullError("full"), OperationalError("INSERT", {}, Exception("database down"))]
    )
    def test_a_requeue_that_fails_keeps_the_sync_waiting_without_counting_it(self, states, error):
        job, retry_at = _deferred(states)

        assert _redispatch(states, Calls(error)) == 0

        state = states.get(MOCK_USER_ID, _Kinds.RANGE)
        assert (state.status, state.retry_at, state.deferrals_without_progress) == (Status.QUEUED, retry_at, 1)
        assert states.list_deferred(_Kinds.RANGE) == [(MOCK_USER_ID, job.id, retry_at)]

    def test_a_sync_whose_state_is_gone_is_dropped(self, states, memory):
        _deferred(states)
        memory.delete(core_attempt_state.key("feature", "sync:state", f"{MOCK_USER_ID}:range"))
        requeue = Calls()

        assert _redispatch(states, requeue) == 0

        assert requeue.calls == []
        assert states.list_deferred(_Kinds.RANGE) == []

    def test_a_sync_that_finished_meanwhile_is_dropped(self, states):
        job, _retry_at = _deferred(states)
        states.set_status(MOCK_USER_ID, _Kinds.RANGE, Status.FAILED, job_id=job.id)
        requeue = Calls()

        assert _redispatch(states, requeue) == 0

        assert requeue.calls == []
        assert states.list_deferred(_Kinds.RANGE) == []

    def test_a_deferred_sync_delivered_again_that_fails_for_a_retry_is_left_to_that_retry(self, states):
        job, _retry_at = _deferred(states)

        with pytest.raises(RuntimeError):
            core_sync_runner.run_recorded(
                states, MOCK_USER_ID, _Kinds.RANGE, job.id, _raise(RuntimeError("boom")), will_retry=True
            )
        requeue = Calls()

        assert _redispatch(states, requeue) == 0

        assert requeue.calls == []
        assert states.get(MOCK_USER_ID, _Kinds.RANGE).status == Status.QUEUED
        assert states.list_deferred(_Kinds.RANGE) == []

    def test_a_deferred_sync_delivered_again_that_meets_the_limit_again_is_listed_anew(self, states):
        job, _retry_at = _deferred(states)
        later = platform_clock().now() + timedelta(minutes=15)

        core_sync_runner.run_recorded(
            states,
            MOCK_USER_ID,
            _Kinds.RANGE,
            job.id,
            _raise(_rate_limited(later)),
            will_retry=True,
            defers=(core_exceptions.TooManyRequestsError,),
        )

        assert states.list_deferred(_Kinds.RANGE) == [(MOCK_USER_ID, job.id, later)]

    def test_a_sync_that_runs_again_meanwhile_is_dropped(self, states):
        job, _retry_at = _deferred(states)
        states.set_status(MOCK_USER_ID, _Kinds.RANGE, Status.RUNNING, job_id=job.id)
        requeue = Calls()

        assert _redispatch(states, requeue) == 0

        assert requeue.calls == []
        assert states.list_deferred(_Kinds.RANGE) == []

    def test_a_sync_delivered_again_as_the_redispatch_queues_it_is_left_to_that_run(self, states, monkeypatch):
        job, _retry_at = _deferred(states)
        read = states.get

        def read_just_before_the_run_starts(*args, **kwargs):
            state = read(*args, **kwargs)
            states.set_status(MOCK_USER_ID, _Kinds.RANGE, Status.RUNNING, job_id=job.id)
            return state

        monkeypatch.setattr(states, "get", read_just_before_the_run_starts)
        requeue = Calls()

        assert _redispatch(states, requeue) == 0

        assert requeue.calls == []
        assert read(MOCK_USER_ID, _Kinds.RANGE).status == Status.RUNNING

    def test_a_sync_deferred_again_as_the_redispatch_queues_it_waits_for_its_new_time(self, states, monkeypatch):
        job, _retry_at = _deferred(states)
        later = platform_clock().now() + timedelta(minutes=15)
        read = states.get

        def read_just_before_the_new_wait(*args, **kwargs):
            state = read(*args, **kwargs)
            states.defer(MOCK_USER_ID, _Kinds.RANGE, job_id=job.id, retry_at=later, now=platform_clock().now())
            return state

        monkeypatch.setattr(states, "get", read_just_before_the_new_wait)

        assert _redispatch(states, Calls()) == 0

        assert states.list_deferred(_Kinds.RANGE) == [(MOCK_USER_ID, job.id, later)]
        assert read(MOCK_USER_ID, _Kinds.RANGE).retry_at == later

    def test_a_pass_handed_over_is_queued_again_from_its_cursor(self, states):
        job = _ranged(states)
        states.set_status(MOCK_USER_ID, _Kinds.RANGE, Status.RUNNING, job_id=job.id, cursor=_CURSOR)
        core_sync_runner.hand_over_next_pass(states, MOCK_USER_ID, _Kinds.RANGE, job.id)
        requeue = Calls()

        assert _redispatch(states, requeue) == 1

        assert requeue.calls[0][:2] == (MOCK_USER_ID, job.id)
        assert requeue.calls[0][2].cursor == _CURSOR
        assert states.list_deferred(_Kinds.RANGE) == []

    def test_a_pass_handed_over_that_cannot_be_queued_again_waits_for_the_next_pass_without_a_wait(self, states):
        job = _ranged(states)
        states.set_status(MOCK_USER_ID, _Kinds.RANGE, Status.RUNNING, job_id=job.id, cursor=_CURSOR)
        core_sync_runner.hand_over_next_pass(states, MOCK_USER_ID, _Kinds.RANGE, job.id)

        assert _redispatch(states, Calls(core_local_pool.PoolFullError("full"))) == 0

        state = states.get(MOCK_USER_ID, _Kinds.RANGE)
        assert (state.status, state.retry_at, state.deferrals_without_progress) == (Status.QUEUED, None, 0)
        assert [deferred[1] for deferred in states.list_deferred(_Kinds.RANGE)] == [job.id]

    @pytest.mark.parametrize(("ranged", "queued"), [(True, 0), (False, 1)])
    def test_a_sync_without_a_range_is_dropped_only_for_a_ranged_kind(self, states, ranged, queued):
        _deferred(states, ranged=False)

        assert _redispatch(states, Calls(), ranged=ranged) == queued

    def test_other_kinds_are_left_alone(self, states):
        _deferred(states)
        gear = _begin(states)
        states.defer(MOCK_USER_ID, _Kinds.GEAR, job_id=gear.id, retry_at=_RETRY_AT, now=platform_clock().now())

        _redispatch(states, Calls())

        assert states.list_deferred(_Kinds.GEAR) == [(MOCK_USER_ID, gear.id, _RETRY_AT)]
