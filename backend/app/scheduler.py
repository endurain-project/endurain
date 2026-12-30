"""Entry point of the dedicated scheduler: the work an API with ``SCHEDULER_ENABLED=false`` leaves out.

Runs the recurring jobs, the audit maintenance, the outbox relay, the lease reaper and the startup tasks, so their
load does not grow with the number of API replicas and a rolling deploy does not repeat them. It consumes no event and
runs no durable job: what it publishes goes through the outbox to the workers. It serves nothing over HTTP but its
health probes (``probes.py``), on ``HEALTH_PORT``.

Deploy with ``APP_ROLE=scheduler`` (see ``docker/start.sh``). One is enough; several are safe, as a locked job runs
once per interval across them. It applies no migration and waits until the schema is current.
"""

import asyncio
import threading

import jasil.jobs.registry as jobs_registry
import jasil.lifecycle as jasil_lifecycle
import jasil.runtime as platform_runtime

import bootstrap
import core.config as core_config
import core.logger as core_logger
import core.scheduler as core_scheduler
import migrations.startup as migrations_startup
import model_registry as orm_model_registry
import module_registry as runtime_module_registry
import probes as health_probes

logger = core_logger.get_logger(__name__)

#: Seconds between two ticks of the event loop, which runs the recurring jobs.
TICK_SECONDS = 5.0
#: How long the event loop may stay silent before the liveness probe fails.
MAX_SILENCE_SECONDS = 60.0


async def _keep_ticking(probes: health_probes.BackgroundProbes) -> None:
    """Tell the liveness probe that the event loop runs, until cancelled.

    Args:
        probes: Told at every tick.
    """
    while True:
        probes.tick()
        await asyncio.sleep(TICK_SECONDS)


async def run_scheduler_process(stop: threading.Event) -> None:
    """Build the platform, start the scheduler and run the startup tasks, then wait until stopped.

    Args:
        stop: Set to end the process, as on a shutdown signal.

    Raises:
        OSError: When the deployment has no durable jobs or no shared state, so the API must run the scheduler, or
            when ``HEALTH_PORT`` is taken.
        OperationalError: When the database cannot be reached while checking its schema.
    """
    logger.info("Scheduler starting", extra=core_logger.context(console=True, version=core_config.API_VERSION))
    core_config.check_scheduler_role()
    probes = health_probes.BackgroundProbes(stop)
    with health_probes.listening(probes, core_config.settings.HEALTH_PORT):
        await _schedule(stop, probes)


async def _schedule(stop: threading.Event, probes: health_probes.BackgroundProbes) -> None:
    """Wait until the schema is current, then build the platform and run the scheduler until stopped.

    Args:
        stop: Set to end the process.
        probes: Told that the event loop runs.
    """
    await asyncio.to_thread(migrations_startup.wait_for_current_schema, stop)
    if stop.is_set():
        logger.info("Scheduler stopped before the schema was current", extra=core_logger.context(console=True))
        return
    # This process does not import the whole module tree, so the ORM registry would miss the models no job touches,
    # which the relationships of those one does touch name.
    orm_model_registry.import_all_models()
    platform_runtime.set_active_platform(bootstrap.build_platform(core_config.settings))
    probes.start(max_silence_seconds=MAX_SILENCE_SECONDS)
    ticking = asyncio.create_task(_keep_ticking(probes))
    try:
        runtime_module_registry.configure_application()
        # The relay turns an event into one job per registered handler, and a publisher takes the outbox only for an
        # event that has one, so this process needs the registry although it runs no job.
        runtime_module_registry.register_durable_handlers(jobs_registry.registry)
        bootstrap.start_scheduler()
        # Off the event loop, which the recurring jobs and the liveness probe need while a slow one runs.
        await asyncio.to_thread(bootstrap.run_startup_tasks)
        logger.info("Scheduler started", extra=core_logger.context(console=True))
        await asyncio.to_thread(stop.wait)
    finally:
        ticking.cancel()
        # Stop what calls into the platform before the platform itself.
        core_scheduler.stop_scheduler()
        runtime_module_registry.shutdown_module_pools()
        jasil_lifecycle.shutdown()
    logger.info("Scheduler stopped", extra=core_logger.context(console=True))


def main() -> None:
    """Validate the environment, configure logging and run the scheduler process."""
    core_config.check_environment()
    core_logger.setup_main_logger()
    stop = threading.Event()
    bootstrap.stop_on_signal(stop)
    asyncio.run(run_scheduler_process(stop))


if __name__ == "__main__":  # pragma: no cover - process entrypoint
    main()
