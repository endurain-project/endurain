"""What the entry points share: the platform a process runs on, the recurring work and how a process stops.

The composition itself (which contributors, subscribers and jobs exist) is :mod:`module_registry`'s; each entry point
decides what of it to start.
"""

import asyncio
import signal
import threading
from collections.abc import Callable
from types import FrameType

import jasil.container as platform_container
import jasil.jobs.service as jobs_service
import jasil.settings as jasil_settings

import core.config as core_config
import core.logger as core_logger
import core.platform_settings as core_platform_settings
import core.scheduler as core_scheduler
import module_registry as runtime_module_registry

logger = core_logger.get_logger(__name__)


def build_platform(settings: core_config.Settings) -> platform_container.Platform:
    """Install the platform's settings and build it; the caller publishes it.

    Args:
        settings: The application settings the platform's are derived from.

    Returns:
        The platform, with nothing started: no bus consumer, no realtime subscription, no worker.
    """
    substrate_settings = core_platform_settings.build_jasil_settings(
        settings,
        plain_areas=runtime_module_registry.storage_plain_areas(),
        isolation_preload=runtime_module_registry.isolation_preload(),
    )
    jasil_settings.configure(substrate_settings)
    return platform_container.build_platform(substrate_settings, sources=runtime_module_registry.runtime_sources())


def start_scheduler() -> None:
    """Start the scheduler with every recurring job and, with durable jobs, the outbox relay and the lease reaper.

    Called on the event loop the jobs run on. Any number of processes may do it at once: a locked job runs once per
    interval across them, and the relay and the reaper coordinate with ``SELECT ... FOR UPDATE SKIP LOCKED``.
    """
    # The composition root collects each module's own declaration; the scheduler knows how to schedule, never what.
    core_scheduler.start_scheduler([*core_scheduler.platform_jobs(), *runtime_module_registry.recurring_jobs()])
    if core_config.settings.JOBS_ENABLED:
        jobs_service.schedule_job_maintenance(core_scheduler.scheduler)


def run_startup_tasks() -> None:
    """Run every module's startup tasks, each on its own so that one failing does not stop the others."""
    for task in runtime_module_registry.startup_tasks():
        logger.info(task.description, extra=core_logger.context(console=True))
        safe_run(task.name, task.run)


def safe_run[T, **P](label: str, func: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T | None:
    """Run best-effort work, logging its failure instead of raising it.

    Args:
        label: Names the work in the log.
        func: The work.
        *args: Positional arguments of the work.
        **kwargs: Keyword arguments of the work.

    Returns:
        What the work returned, or ``None`` when it failed.
    """
    try:
        return func(*args, **kwargs)
    except Exception as err:
        logger.error("Startup task failed", exc_info=err, extra=core_logger.context(task=label))
        return None


def stop_on_signal(stop: threading.Event) -> None:
    """Set an event on SIGTERM and SIGINT, for a process that has no web server to handle them.

    Args:
        stop: What the process waits on.
    """

    def _handle(signum: int, _frame: FrameType | None) -> None:
        logger.info("Received a signal; shutting down", extra=core_logger.context(console=True, signal=signum))
        stop.set()

    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)


def drain_on_sigterm(stopping: threading.Event, drain_seconds: int) -> None:
    """Keep serving for a while after SIGTERM, so a load balancer that sees the process stopping can move its traffic.

    Called on the event loop once the application has started, when the web server has installed its own handler. The
    signal sets the event at once and reaches that handler after the drain. A second one reaches it immediately.

    Args:
        stopping: Set on the first signal; the readiness probe reads it.
        drain_seconds: How long to keep serving; 0 stops at once.
    """
    if threading.current_thread() is not threading.main_thread():
        # Only the main thread may install a handler; the web server skips its own there too.
        return
    stop_server = signal.getsignal(signal.SIGTERM)
    if not callable(stop_server) or isinstance(stop_server, int):
        # No handler to pass the signal on to: the default action ends the process.
        return
    loop = asyncio.get_running_loop()

    def _drain() -> None:
        logger.info(
            "Received SIGTERM; serving until the drain ends",
            extra=core_logger.context(console=True, drain_seconds=drain_seconds),
        )
        loop.call_later(drain_seconds, stop_server, signal.SIGTERM, None)

    def _handle(signum: int, frame: FrameType | None) -> None:
        if stopping.is_set() or drain_seconds == 0:
            stopping.set()
            stop_server(signum, frame)
            return
        stopping.set()
        loop.call_soon_threadsafe(_drain)

    signal.signal(signal.SIGTERM, _handle)
