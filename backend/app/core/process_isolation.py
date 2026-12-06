"""Run pure work in a child process the caller can time out, cap in memory and survive.

Python cannot kill a thread, so work that a hostile input could keep running (parsing an uploaded file) runs in a child
process instead: the caller's thread waits on a pipe, which does not hold the GIL. The child sets a data-segment limit
(``RLIMIT_DATA``) before it runs the work; unlike an address-space limit it counts what is allocated, not what the
interpreter and its libraries have mapped. It sets a CPU-time limit (``RLIMIT_CPU``) too: the CPU the work spends
depends on its input alone, so going past it is the input's doing, while the caller's wall-clock timeout, which a busy
host also reaches, only says the work did not finish.

The warnings the work raises come back with its result, so the caller can log them where its log handlers are: a child
has none, and a warning it printed would reach stderr with nothing to say which work raised it.

There is no pool: each call starts one child from the caller's thread, so the callers' own pools bound how many run at
once. Children start from a ``forkserver`` that never holds the parent's threads; :func:`preload` imports the work's
modules into it once, so a child starts in milliseconds. Children are daemons and end with the parent.

Generic enough to belong in ``jasil``; it moves there once ``jasil`` offers isolated execution.
"""

import multiprocessing
import resource
import signal
import traceback
import warnings
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from multiprocessing.connection import Connection

_CONTEXT = multiprocessing.get_context("forkserver")

#: How many distinct warning messages a child sends back; a hostile input can raise one for every few bytes it holds.
MAX_WARNINGS = 20


@dataclass(frozen=True, slots=True)
class Isolated[R]:
    """What isolated work returned, and the warnings it raised.

    Attributes:
        value: What the work returned.
        warnings: The first :data:`MAX_WARNINGS` distinct warning messages, in the order they were raised.
        warning_count: How many distinct warning messages the work raised, those past the first included.
    """

    value: R
    warnings: tuple[str, ...]
    warning_count: int


class IsolationTimeoutError(RuntimeError):
    """Raised when isolated work spent more CPU time than its limit; the kernel ended the child."""


class IsolationStalledError(RuntimeError):
    """Raised when isolated work did not finish within its timeout though under its CPU limit; the child was killed."""


class IsolationMemoryError(RuntimeError):
    """Raised when isolated work needed more memory than its limit."""


class IsolationCrashedError(RuntimeError):
    """Raised when there was no answer to read: the child did not start, was killed, exited or could not send it."""


def preload(modules: Sequence[str]) -> None:
    """Import modules into the fork server when it starts, so every child has them without importing them itself.

    The process's entrypoint script is imported there too: a child whose fork server lacks it runs it again before
    the work, and an entrypoint such as ``worker.py`` imports the whole application. It is imported as
    ``__mp_main__``, so an entrypoint must start its process only under ``if __name__ == "__main__":``; one that does
    not runs a second copy of itself inside the fork server, which then never starts a child.

    Takes effect only before the first isolated call of the process starts the fork server. A module that fails to
    import there is reported on stderr and imported by each child instead, which is slower but not wrong.

    Args:
        modules: Importable module names.
    """
    _CONTEXT.set_forkserver_preload(["__main__", *modules], on_error="warn")


def _work_in_child[R](
    sender: Connection, target: Callable[..., R], args: tuple[object, ...], cpu_limit: int, memory_limit: int
) -> None:
    """Run the work under the CPU and memory limits and send back its result and warnings, or the exception it raised.

    Args:
        sender: The pipe end to the caller.
        target: The work.
        args: Its arguments.
        cpu_limit: The CPU seconds after which the kernel ends the child with ``SIGXCPU``.
        memory_limit: The data-segment limit in bytes.
    """
    resource.setrlimit(resource.RLIMIT_DATA, (memory_limit, memory_limit))
    # SIGXCPU at the soft limit ends the child; the hard limit a second later kills one that outlives it. A child the
    # signal ends writes no core file.
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit, cpu_limit + 1))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        # The child runs only this work, on one thread, so changing the process-wide warning state is safe here.
        # ``default`` records a warning once per message and place, so one the work repeats is held once; distinct
        # ones are bounded by the memory limit.
        with warnings.catch_warnings(record=True, action="default") as raised:
            value = target(*args)
        messages = tuple(dict.fromkeys(str(warning.message) for warning in raised))
        outcome: tuple[str, object] = ("result", Isolated(value, messages[:MAX_WARNINGS], len(messages)))
    except MemoryError:
        outcome = ("memory", None)
    except Exception as err:
        # Handed to the caller, which raises it: the child is only where the work ran.
        err.add_note(f"Raised in an isolated child process:\n{traceback.format_exc()}")
        outcome = ("error", err)
    with sender:
        sender.send(outcome)


def run[R](
    target: Callable[..., R], /, *args: object, cpu_limit: int, timeout: float, memory_limit: int
) -> Isolated[R]:
    """Run ``target(*args)`` in a child process and return its result with the warnings it raised.

    Args:
        target: A module-level callable; it, its arguments and its result must be picklable.
        *args: Its arguments.
        cpu_limit: CPU seconds the work may spend before the kernel ends the child.
        timeout: Seconds the caller waits before it kills the child; longer than ``cpu_limit``, so work that keeps
            the CPU busy reaches its CPU limit first.
        memory_limit: Bytes of data the child may allocate.

    Returns:
        What ``target`` returned and the warnings it raised.

    Raises:
        IsolationTimeoutError: When the work spent more than ``cpu_limit`` of CPU time.
        IsolationStalledError: When the work ran past ``timeout`` within its CPU limit.
        IsolationMemoryError: When the work needed more than ``memory_limit``.
        IsolationCrashedError: When the child did not start, ended without an answer, or sent one the caller cannot
            read.
        Exception: Whatever ``target`` raised, with the child's traceback as a note.
    """
    receiver, sender = _CONTEXT.Pipe(duplex=False)
    process = _CONTEXT.Process(target=_work_in_child, args=(sender, target, args, cpu_limit, memory_limit), daemon=True)
    try:
        try:
            process.start()
        except Exception as err:
            # A fork that fails, or a fork server that is gone, says nothing of the work.
            raise IsolationCrashedError("The isolated work could not start") from err
        sender.close()
        if not receiver.poll(timeout):
            process.kill()
            raise IsolationStalledError(f"The isolated work took longer than {timeout} s")
        try:
            kind, value = receiver.recv()  # (kind, value) as _work_in_child sends it
        except EOFError:
            process.join()
            if process.exitcode == -signal.SIGXCPU:
                raise IsolationTimeoutError(f"The isolated work spent more than {cpu_limit} s of CPU time") from None
            raise IsolationCrashedError(
                f"The isolated work ended without an answer (exit code {process.exitcode})"
            ) from None
        except Exception as err:
            # The answer arrived but cannot be rebuilt here: a defect of the work's result, not of its input.
            raise IsolationCrashedError("The isolated work sent an answer the caller cannot read") from err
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
