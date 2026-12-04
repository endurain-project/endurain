"""Run pure work in a child process the caller can time out, cap in memory and survive.

Python cannot kill a thread, so work that a hostile input could keep running (parsing an uploaded file) runs in a child
process instead: the caller's thread waits on a pipe, which does not hold the GIL, and kills the child when the
timeout passes. The child sets a data-segment limit (``RLIMIT_DATA``) before it runs the work; unlike an
address-space limit it counts what is allocated, not what the interpreter and its libraries have mapped.

There is no pool: each call starts one child from the caller's thread, so the callers' own pools bound how many run at
once. Children start from a ``forkserver`` that never holds the parent's threads; :func:`preload` imports the work's
modules into it once, so a child starts in milliseconds. Children are daemons and end with the parent.

Generic enough to belong in ``jasil``; it moves there once ``jasil`` offers isolated execution.
"""

import multiprocessing
import resource
import traceback
from collections.abc import Callable, Sequence
from multiprocessing.connection import Connection

_CONTEXT = multiprocessing.get_context("forkserver")


class IsolationTimeoutError(RuntimeError):
    """Raised when isolated work did not finish within its timeout; the child was killed."""


class IsolationMemoryError(RuntimeError):
    """Raised when isolated work needed more memory than its limit."""


class IsolationCrashedError(RuntimeError):
    """Raised when the child ended without an answer: killed, exited or unable to send its result back."""


def preload(modules: Sequence[str]) -> None:
    """Import modules into the fork server when it starts, so every child has them without importing them itself.

    Takes effect only before the first isolated call of the process starts the fork server. A module that fails to
    import there is reported on stderr and imported by each child instead, which is slower but not wrong.

    Args:
        modules: Importable module names.
    """
    _CONTEXT.set_forkserver_preload(list(modules), on_error="warn")


def _work_in_child[R](
    sender: Connection, target: Callable[..., R], args: tuple[object, ...], memory_limit: int
) -> None:
    """Run the work under the memory limit and send back its result or the exception it raised.

    Args:
        sender: The pipe end to the caller.
        target: The work.
        args: Its arguments.
        memory_limit: The data-segment limit in bytes.
    """
    resource.setrlimit(resource.RLIMIT_DATA, (memory_limit, memory_limit))
    try:
        outcome: tuple[str, object] = ("result", target(*args))
    except MemoryError:
        outcome = ("memory", None)
    except Exception as err:
        # Handed to the caller, which raises it: the child is only where the work ran.
        err.add_note(f"Raised in an isolated child process:\n{traceback.format_exc()}")
        outcome = ("error", err)
    with sender:
        sender.send(outcome)


def run[R](target: Callable[..., R], /, *args: object, timeout: float, memory_limit: int) -> R:
    """Run ``target(*args)`` in a child process and return its result.

    Args:
        target: A module-level callable; it, its arguments and its result must be picklable.
        *args: Its arguments.
        timeout: Seconds the work may take before the child is killed.
        memory_limit: Bytes of data the child may allocate.

    Returns:
        What ``target`` returned.

    Raises:
        IsolationTimeoutError: When the work ran past ``timeout``.
        IsolationMemoryError: When the work needed more than ``memory_limit``.
        IsolationCrashedError: When the child ended without sending an answer back.
        Exception: Whatever ``target`` raised, with the child's traceback as a note.
    """
    receiver, sender = _CONTEXT.Pipe(duplex=False)
    process = _CONTEXT.Process(target=_work_in_child, args=(sender, target, args, memory_limit), daemon=True)
    try:
        process.start()
        sender.close()
        if not receiver.poll(timeout):
            process.kill()
            raise IsolationTimeoutError(f"The isolated work took longer than {timeout} s")
        try:
            kind, value = receiver.recv()  # (kind, value) as _work_in_child sends it
        except EOFError:
            process.join()
            raise IsolationCrashedError(
                f"The isolated work ended without an answer (exit code {process.exitcode})"
            ) from None
    finally:
        sender.close()
        receiver.close()
        if process.pid is not None:
            # Killed whatever ended the wait, so the caller never waits out the work; a child that answered has
            # nothing left to do.
            if process.is_alive():
                process.kill()
            process.join()
            process.close()
    if kind == "memory":
        raise IsolationMemoryError(f"The isolated work needed more than {memory_limit} bytes")
    if kind == "error":
        raise value
    return value
