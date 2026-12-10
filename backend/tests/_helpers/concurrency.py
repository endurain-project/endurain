"""Helpers for tests where one database session must wait for another's lock."""

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker


def wait_until_a_session_waits_for_a_lock(
    factory: sessionmaker[Session], timeout: float = 10.0, *, unless_done: Worker | None = None
) -> None:
    """Block until another session of this database waits on a lock, so a test acts at that exact point.

    Args:
        factory: The session factory of the test database.
        timeout: Seconds to wait before failing.
        unless_done: A worker whose finishing also ends the wait, for a test where that worker waits on a lock only
            when the code under test takes one.

    Raises:
        AssertionError: If no session waited for a lock in time.
    """
    deadline = time.monotonic() + timeout
    with factory() as probe:
        while time.monotonic() < deadline:
            if unless_done is not None and unless_done.done:
                return
            waiting = probe.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND wait_event_type = 'Lock' AND pid <> pg_backend_pid()"
                )
            )
            if waiting:
                return
            # PostgreSQL reads pg_stat_activity once per transaction, so each poll needs a transaction of its own.
            probe.rollback()
            threading.Event().wait(0.02)
    raise AssertionError("no session waited for a lock")


class Worker:
    """Runs a function on a thread of its own and keeps what it returned or raised."""

    def __init__(self, work: Callable[[], Any]) -> None:
        self.result: Any = None
        self.error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, args=(work,))
        self._thread.start()

    def _run(self, work: Callable[[], Any]) -> None:
        try:
            self.result = work()
        except BaseException as err:
            self.error = err

    @property
    def done(self) -> bool:
        """Whether the function has finished."""
        return not self._thread.is_alive()

    def join(self) -> None:
        """Wait for the function to finish, failing when it does not."""
        self._thread.join(timeout=20)
        assert not self._thread.is_alive(), "the worker did not finish: a lock was never released"


def run_while_held(
    factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    target: object,
    name: str,
    first: Callable[[Session], Any],
    second: Callable[[Session], Any],
) -> tuple[Worker, Worker]:
    """Hold ``first`` right after its call of ``target.name`` while ``second`` runs, then let ``first`` finish.

    ``second`` runs until it ends or waits on a lock, so the test shows whether a lock taken before that call keeps
    the two apart. Each runs in a session of its own; only the first call of ``target.name`` is held.

    Args:
        factory: The session factory of the test database.
        monkeypatch: Replaces ``target.name`` for the test.
        target: The module whose function to hold after.
        name: The function's name.
        first: The work that is held, given its session.
        second: The work that runs meanwhile, given its session.

    Returns:
        The two finished workers, ``first``'s then ``second``'s.
    """
    reached, release = threading.Event(), threading.Event()
    real = getattr(target, name)

    def held(*args: Any, **kwargs: Any) -> Any:
        result = real(*args, **kwargs)
        if not reached.is_set():
            reached.set()
            release.wait(timeout=20)
        return result

    def in_session(work: Callable[[Session], Any]) -> Any:
        with factory() as db:
            return work(db)

    monkeypatch.setattr(target, name, held)
    held_worker = Worker(lambda: in_session(first))
    assert reached.wait(timeout=20), f"{name} was never called"
    other_worker = Worker(lambda: in_session(second))
    wait_until_a_session_waits_for_a_lock(factory, unless_done=other_worker)
    release.set()
    held_worker.join()
    other_worker.join()
    return held_worker, other_worker
