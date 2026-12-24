"""The real scheduler entry point, with the first run of every locked job due seconds after the start.

In production a locked job first runs five minutes after the start. One more locked job is added, whose runs a test
can count. Everything else is the unmodified process.
"""

# ruff: noqa: T201 - a process entry point: it prints for its parent.

import os
import sys

sys.path.insert(0, ".")

import core.scheduler as core_scheduler
import module_registry


def _probe() -> None:
    print(f"PROBE-RUN pid={os.getpid()}", flush=True)


# Guarded: the fork server that starts the parse children imports this script too, as ``__mp_main__``.
if __name__ == "__main__":
    core_scheduler.FIRST_RUN_DELAY_MINUTES = 0.1
    _declared = module_registry.recurring_jobs
    module_registry.recurring_jobs = lambda: (
        *_declared(),
        core_scheduler.ScheduledJob(_probe, 60, "count the runs of a locked job", lock_name="tests.probe"),
    )

    import scheduler

    scheduler.main()
