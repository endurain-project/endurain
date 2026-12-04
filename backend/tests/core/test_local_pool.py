import contextvars
import logging
import threading

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

import core.exceptions as core_exceptions
import core.local_pool as core_local_pool
import core.middleware_request_id as core_middleware_request_id
import core.request_context as core_request_context
from tests.core._logs import capture


@pytest.fixture
def pool():
    pool = core_local_pool.BoundedPool("test-pool", workers=1, max_pending=2)
    yield pool
    pool.shutdown(wait=True)


def _blocked_job(started: threading.Event, release: threading.Event):
    def run() -> None:
        started.set()
        release.wait(timeout=5)

    return run


def test_runs_a_job_and_returns_its_result(pool):
    assert pool.submit(lambda value: value * 2, 21).result(timeout=5) == 42


def test_refuses_a_job_past_the_bound_and_takes_it_again_when_one_finishes(pool):
    started, release = threading.Event(), threading.Event()
    first = pool.submit(_blocked_job(started, release))
    started.wait(timeout=5)
    second = pool.submit(lambda: None)

    assert not pool.has_capacity()
    with pytest.raises(core_local_pool.PoolFullError) as full:
        pool.submit(lambda: None)
    assert isinstance(full.value, core_exceptions.ServiceUnavailableError)

    release.set()
    first.result(timeout=5)
    second.result(timeout=5)
    assert pool.has_capacity()
    assert pool.submit(lambda: "ok").result(timeout=5) == "ok"


def test_require_capacity_refuses_a_full_pool_without_taking_a_slot(pool):
    started, release = threading.Event(), threading.Event()
    pool.submit(_blocked_job(started, release))
    started.wait(timeout=5)
    pool.require_capacity()
    pool.submit(lambda: None)

    with pytest.raises(core_local_pool.PoolFullError):
        pool.require_capacity()
    release.set()


def test_waits_for_a_slot_when_asked_to(pool):
    started, release = threading.Event(), threading.Event()
    pool.submit(_blocked_job(started, release))
    started.wait(timeout=5)
    pool.submit(lambda: None)
    timer = threading.Timer(0.2, release.set)
    timer.start()

    assert pool.submit_waiting(5, lambda: "late").result(timeout=5) == "late"


def test_a_failing_job_frees_its_slot(pool):
    def boom() -> None:
        raise RuntimeError("nope")

    future = pool.submit(boom)
    with pytest.raises(RuntimeError):
        future.result(timeout=5)

    assert pool.submit(lambda: 1).result(timeout=5) == 1
    assert pool.has_capacity()


def test_starts_again_after_a_shutdown(pool):
    pool.submit(lambda: None).result(timeout=5)
    pool.shutdown(wait=True)

    assert pool.submit(lambda: "restarted").result(timeout=5) == "restarted"


def test_submit_if_running_runs_a_follow_up_on_the_running_threads(pool):
    first = pool.submit(lambda: pool.submit_if_running(lambda: "follow-up"))

    follow_up = first.result(timeout=5)

    assert follow_up is not None
    assert follow_up.result(timeout=5) == "follow-up"


def test_submit_if_running_neither_runs_nor_starts_the_threads_after_a_shutdown(pool):
    pool.submit(lambda: None).result(timeout=5)
    pool.shutdown(wait=True)

    assert pool.submit_if_running(lambda: "late") is None
    assert pool.has_capacity()
    assert pool._executor is None


def test_submit_if_running_refuses_a_full_pool(pool):
    started, release = threading.Event(), threading.Event()
    pool.submit(_blocked_job(started, release))
    started.wait(timeout=5)
    pool.submit(lambda: None)

    with pytest.raises(core_local_pool.PoolFullError):
        pool.submit_if_running(lambda: None)
    release.set()


class _ReportingCondition(threading.Condition):
    """A condition that sets ``waited`` when a thread finds it held by another and has to wait for it."""

    def __init__(self, waited: threading.Event) -> None:
        super().__init__()
        self._waited = waited

    def __enter__(self) -> bool:
        if not self.acquire(blocking=False):
            self._waited.set()
            self.acquire()
        return True


def test_submit_if_running_racing_a_shutdown_hands_the_job_over_before_it_without_an_error(pool, monkeypatch):
    """A shutdown that starts while a job is handed over waits for the hand-over, then cancels or ends the job."""
    warmed_up = threading.Event()
    pool.submit(lambda: None).add_done_callback(lambda _future: warmed_up.set())
    assert warmed_up.wait(timeout=5)
    # Set by the shutdown once it has run, or once it has to wait for the pool's lock.
    progressed = threading.Event()
    monkeypatch.setattr(pool, "_changed", _ReportingCondition(progressed))
    executor = pool._executor
    assert executor is not None
    hand_over = executor.submit

    def shut_down() -> None:
        pool.shutdown()
        progressed.set()

    shutter = threading.Thread(target=shut_down)

    def submit_racing_a_shutdown(job, /):
        shutter.start()
        assert progressed.wait(timeout=5)
        return hand_over(job)

    monkeypatch.setattr(executor, "submit", submit_racing_a_shutdown)

    with capture(core_local_pool.logger) as logs:
        follow_up = pool.submit_if_running(lambda: "follow-up")
        assert follow_up is not None
        settled = threading.Event()
        follow_up.add_done_callback(lambda _future: settled.set())
        shutter.join(timeout=5)
        assert settled.wait(timeout=5)

    assert not shutter.is_alive()
    assert follow_up.cancelled() or follow_up.result() == "follow-up"
    assert pool._pending == 0
    assert pool.submit_if_running(lambda: "late") is None
    assert [record.getMessage() for record in logs.records if record.levelno >= logging.ERROR] == []


def test_jobs_run_under_the_submitters_context(pool):
    var = contextvars.ContextVar("request_id", default="none")
    var.set("req-1")

    assert pool.submit(var.get).result(timeout=5) == "req-1"


def test_a_job_keeps_the_request_id_but_not_the_request(pool):
    seen = {}

    def handler(request):
        seen["in_request"] = core_request_context.get_current_request() is not None
        seen["in_job"] = pool.submit(
            lambda: (core_request_context.get_current_request(), core_middleware_request_id.get_request_id())
        ).result(timeout=5)
        return PlainTextResponse("OK")

    app = Starlette(routes=[Route("/queue", handler)])
    app.add_middleware(core_request_context.RequestContextMiddleware)
    app.add_middleware(core_middleware_request_id.RequestIdMiddleware)

    response = TestClient(app).get("/queue", headers={"X-Request-ID": "req-42"})

    assert response.status_code == 200
    assert seen["in_request"] is True
    # The job is the system's own work, as on a durable worker, yet its logs and rows still name the request.
    assert seen["in_job"] == (None, "req-42")
    # Clearing the job's copy leaves the submitter's request in place.
    assert core_request_context.get_current_request() is None
