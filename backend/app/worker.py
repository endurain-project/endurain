"""Standalone durable-job worker process entrypoint.

Runs outside the API to drain the ``processing_jobs`` queue so job processing
scales independently of request handling. It shares the same database, config,
and platform substrate as the API. The API (or a scheduler process) runs the
outbox relay and lease reaper; this process only claims and runs jobs
(competing consumers coordinated by ``SELECT ... FOR UPDATE SKIP LOCKED``).

Deploy with ``APP_ROLE=worker`` (see ``docker/start.sh``). It applies no migration: started before the API or the
migration step (``migrate.py``) has, it waits until the schema is current before it claims a job.

It serves nothing over HTTP but its health probes (``probes.py``), on ``HEALTH_PORT``.
"""

import threading

import jasil.jobs.registry as jobs_registry
import jasil.jobs.service as jobs_service
import jasil.lifecycle as jasil_lifecycle
import jasil.runtime as platform_runtime
import jasil.settings as jasil_settings

import bootstrap
import core.config as core_config
import core.logger as core_logger
import migrations.startup as migrations_startup
import model_registry as orm_model_registry
import module_registry as runtime_module_registry
import probes as health_probes

logger = core_logger.get_logger(__name__)

#: How much longer than the longest a job may run the job loop may stay silent before the liveness probe fails: what
#: the loop does around a job, which includes waiting for a database that does not answer.
_SILENCE_MARGIN_SECONDS = 120


def run_worker_process(stop: threading.Event | None = None) -> None:
    """Build the platform, register durable handlers, and drain jobs until stopped.

    Args:
        stop: Optional stop event; defaults to a fresh event wired to SIGTERM/SIGINT.

    Returns:
        None.

    Raises:
        OSError: When ``JOBS_ENABLED`` is false, since a worker has no queue to drain without it, or when
            ``HEALTH_PORT`` is taken.
        OperationalError: When the database cannot be reached while checking its schema.
    """
    logger.info(
        "Durable job worker starting",
        extra=core_logger.context(console=True, version=core_config.API_VERSION),
    )
    core_config.check_worker_role()
    stop = stop or threading.Event()
    bootstrap.stop_on_signal(stop)
    probes = health_probes.BackgroundProbes(stop)
    with health_probes.listening(probes, core_config.settings.HEALTH_PORT):
        _drain_jobs(stop, probes)


def _drain_jobs(stop: threading.Event, probes: health_probes.BackgroundProbes) -> None:
    """Wait until the schema is current, then build the platform and run jobs until stopped.

    Args:
        stop: Set to end the process.
        probes: Told that the job loop runs.
    """
    migrations_startup.wait_for_current_schema(stop)
    if stop.is_set():
        logger.info("Durable job worker stopped before the schema was current", extra=core_logger.context(console=True))
        return
    # Unlike the API, this process does not import the whole module tree, so
    # the ORM registry would be missing every model a job never touches
    # directly - and a string-target relationship on one that it does touch
    # (Users -> PasswordResetToken) fails to resolve on the first claim.
    orm_model_registry.import_all_models()
    # This process is a dedicated consumer whatever the API's flag says, so the
    # substrate must see the standalone topology it is part of.
    worker_settings = core_config.settings.model_copy(update={"JOBS_RUN_IN_PROCESS_WORKER": False})
    platform_runtime.set_active_platform(bootstrap.build_platform(worker_settings))
    # Register every activity durable-job handler so this worker can resolve any
    # claimed job's subscriber_id back to a handler. Uses the SAME shared surface
    # as main.startup_event (app module_registry) so the two entrypoints
    # cannot drift — a handler registered in one but not the other would leave its
    # jobs unresolvable (and dead-lettered) on a dedicated worker.
    runtime_module_registry.configure_application()
    runtime_module_registry.register_durable_handlers(jobs_registry.registry)
    try:
        queues = core_config.settings.JOBS_QUEUES
        logger.info(
            "Durable job worker serving " + (", ".join(queues) if queues else "every queue"),
            extra=core_logger.context(console=True),
        )
        longest_job_seconds = jasil_settings.get_settings().jobs.max_runtime_seconds
        probes.start(max_silence_seconds=longest_job_seconds + _SILENCE_MARGIN_SECONDS)
        jobs_service.run_job_worker(queues=queues, role="worker", stop=stop, on_tick=probes.tick)
    finally:
        # This process built a platform of its own, so it owns releasing it —
        # under the distributed profile that is a Redis consumer thread and a
        # pool of connections that would otherwise outlive the run.
        # Stop any in-process pool a job handler started here first (each a no-op when it never started), since
        # a pool job still uses the platform.
        runtime_module_registry.shutdown_module_pools()
        jasil_lifecycle.shutdown()
    logger.info("Durable job worker stopped", extra=core_logger.context(console=True))


def main() -> None:
    """Validate the environment, configure logging, and run the worker process."""
    core_config.check_environment()
    core_logger.setup_main_logger()
    run_worker_process()


if __name__ == "__main__":  # pragma: no cover - process entrypoint
    main()
