"""Tests that isolated work runs in a child process the caller can time out, cap in memory and survive."""

import os
import signal
import threading
import time

import pytest

import core.exceptions as core_exceptions
import core.process_isolation as core_process_isolation

_LIMIT = 512 * 1024 * 1024


def _add(first: int, second: int) -> int:
    return first + second


def _pid() -> int:
    return os.getpid()


def _refuse(detail: str) -> None:
    raise core_exceptions.InvalidInputError(detail)


def _spin() -> None:
    while True:
        pass


def _sleep(seconds: float) -> int:
    time.sleep(seconds)
    return os.getpid()


def _allocate(size: int) -> int:
    return len(bytearray(size))


def _exit(code: int) -> None:
    os._exit(code)


def _kill_self() -> None:
    os.kill(os.getpid(), signal.SIGKILL)


def _unpicklable() -> object:
    return threading.Lock()


def _run(target, *args, timeout: float = 30.0, memory_limit: int = _LIMIT):
    return core_process_isolation.run(target, *args, timeout=timeout, memory_limit=memory_limit)


def _children() -> set[int]:
    """Return the pids of this process's direct children that have not been reaped (zombies included)."""
    import multiprocessing

    return {child.pid for child in multiprocessing.active_children() if child.pid is not None}


def test_the_result_comes_back_from_another_process():
    assert _run(_add, 2, 3) == 5
    assert _run(_pid) != os.getpid()


def test_the_targets_own_exception_is_raised_in_the_caller_with_its_message_and_the_childs_traceback():
    with pytest.raises(core_exceptions.InvalidInputError, match="bad file") as raised:
        _run(_refuse, "bad file")

    assert any("_refuse" in note for note in getattr(raised.value, "__notes__", ()))


def test_a_target_past_the_timeout_is_killed_and_reaped():
    started = time.perf_counter()

    with pytest.raises(core_process_isolation.IsolationTimeoutError, match=r"longer than 1\.0 s"):
        _run(_spin, timeout=1.0)

    assert time.perf_counter() - started < 5.0
    assert _children() == set()


def test_a_target_past_the_memory_limit_is_a_memory_error():
    with pytest.raises(core_process_isolation.IsolationMemoryError):
        _run(_allocate, 2 * _LIMIT)


def test_a_target_within_the_memory_limit_runs():
    assert _run(_allocate, 16 * 1024 * 1024) == 16 * 1024 * 1024


@pytest.mark.parametrize(("target", "detail"), [((_exit, 3), "exit code 3"), ((_kill_self,), "exit code -9")])
def test_a_child_that_dies_is_a_crash(target, detail):
    with pytest.raises(core_process_isolation.IsolationCrashedError, match=detail):
        _run(*target)

    assert _children() == set()


def test_a_result_that_cannot_cross_back_is_a_crash():
    with pytest.raises(core_process_isolation.IsolationCrashedError):
        _run(_unpicklable)


def test_another_thread_keeps_running_while_the_caller_waits():
    ticks: list[None] = []
    done = threading.Event()

    def tick() -> None:
        while not done.is_set():
            ticks.append(None)
            time.sleep(0.01)

    ticker = threading.Thread(target=tick)
    ticker.start()
    try:
        _run(_sleep, 0.5)
    finally:
        done.set()
        ticker.join()

    assert len(ticks) >= 20


def test_killing_one_call_leaves_another_running():
    results: list[int] = []
    worker = threading.Thread(target=lambda: results.append(_run(_sleep, 1.5)))
    worker.start()

    with pytest.raises(core_process_isolation.IsolationTimeoutError):
        _run(_spin, timeout=0.5)
    worker.join()

    assert len(results) == 1
