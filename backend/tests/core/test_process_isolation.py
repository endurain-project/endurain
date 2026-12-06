"""Tests that isolated work runs in a child process the caller can time out, cap in memory and survive."""

import asyncio
import os
import signal
import sys
import textwrap
import threading
import time
import warnings
from pathlib import Path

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


def _refuse_to_load() -> None:
    raise TypeError("cannot be rebuilt")


class _Unloadable:
    """Pickles in the child, but cannot be rebuilt in the caller."""

    def __reduce__(self):
        return (_refuse_to_load, ())


def _unloadable() -> object:
    return _Unloadable()


def _warn(*messages: str) -> int:
    for message in messages:
        warnings.warn(message, stacklevel=1)
    return len(messages)


def _run(target, *args, cpu_limit: int = 30, timeout: float = 30.0, memory_limit: int = _LIMIT):
    return core_process_isolation.run(
        target, *args, cpu_limit=cpu_limit, timeout=timeout, memory_limit=memory_limit
    ).value


def _run_isolated(target, *args):
    return core_process_isolation.run(target, *args, cpu_limit=30, timeout=30.0, memory_limit=_LIMIT)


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


def test_the_warnings_the_target_raises_come_back_to_the_caller_and_not_to_stderr(capfd):
    isolated = _run_isolated(_warn, "first", "second", "first")

    assert isolated.value == 3
    assert isolated.warnings == ("first", "second")
    assert isolated.warning_count == 2
    assert capfd.readouterr().err == ""


def test_a_target_that_raises_no_warning_comes_back_with_none():
    isolated = _run_isolated(_add, 2, 3)

    assert (isolated.warnings, isolated.warning_count) == ((), 0)


def test_only_the_first_distinct_warnings_come_back_with_the_count_of_all_distinct_ones():
    messages = [f"field @ {offset}" for offset in range(core_process_isolation.MAX_WARNINGS + 5)]

    isolated = _run_isolated(_warn, *messages)

    assert isolated.warnings == tuple(messages[: core_process_isolation.MAX_WARNINGS])
    assert isolated.warning_count == len(messages)


def test_a_target_past_its_cpu_limit_is_killed_and_reaped():
    started = time.perf_counter()

    with pytest.raises(core_process_isolation.IsolationTimeoutError, match=r"more than 1 s of CPU time"):
        _run(_spin, cpu_limit=1)

    assert time.perf_counter() - started < 5.0
    assert _children() == set()


def test_a_target_past_the_timeout_within_its_cpu_limit_is_stalled_killed_and_reaped():
    # The work waited rather than computed, as it does on a host too busy to run it: that says nothing of the input.
    started = time.perf_counter()

    with pytest.raises(core_process_isolation.IsolationStalledError, match=r"longer than 1\.0 s"):
        _run(_sleep, 10, timeout=1.0)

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


def test_a_result_the_caller_cannot_rebuild_is_a_crash():
    with pytest.raises(core_process_isolation.IsolationCrashedError) as raised:
        _run(_unloadable)

    assert isinstance(raised.value.__cause__, TypeError)
    assert _children() == set()


def test_a_child_that_cannot_start_is_a_crash(monkeypatch):
    def fork_server_gone(_process) -> None:
        raise EOFError("unexpected EOF")

    monkeypatch.setattr(core_process_isolation._CONTEXT.Process, "start", fork_server_gone)

    with pytest.raises(core_process_isolation.IsolationCrashedError) as raised:
        _run(_add, 2, 3)

    assert isinstance(raised.value.__cause__, EOFError)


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

    with pytest.raises(core_process_isolation.IsolationStalledError):
        _run(_sleep, 10, timeout=0.5)
    worker.join()

    assert len(results) == 1


_ENTRYPOINT = """
    import os
    import sys

    with open(sys.argv[1] if __name__ == "__main__" else os.environ["IMPORTS_LOG"], "a") as log:
        log.write(__name__ + "\\n")

    if __name__ == "__main__":
        import core.process_isolation as core_process_isolation

        core_process_isolation.preload(("json",))
        for _ in range(3):
            core_process_isolation.run(os.getpid, cpu_limit=30, timeout=30.0, memory_limit=512 * 1024 * 1024)
"""


async def test_the_entrypoint_is_imported_into_the_fork_server_once_and_not_by_each_child(tmp_path):
    # A process's entrypoint (worker.py) imports the whole application; a child that imported it again would spend
    # that start-up on every call.
    entrypoint = tmp_path / "entrypoint.py"
    entrypoint.write_text(textwrap.dedent(_ENTRYPOINT))
    imports = tmp_path / "imports.log"
    app = Path(core_process_isolation.__file__).parents[1]

    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(entrypoint),
        str(imports),
        env={**os.environ, "PYTHONPATH": str(app), "IMPORTS_LOG": str(imports)},
    )
    await asyncio.wait_for(process.wait(), timeout=60)

    assert process.returncode == 0
    assert imports.read_text().split() == ["__main__", "__mp_main__"]
