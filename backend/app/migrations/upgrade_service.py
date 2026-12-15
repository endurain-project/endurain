"""The upgrade of the stored data to this release, which the API waits for: whether it runs, and how far it is.

A data migration walk closes the API while it runs only when it is listed in :data:`WALKS_CLOSING_THE_API`: one whose
half-done state would mislead a user, such as activities not recomputed yet beside recomputed ones. Any other walk
runs with the API open. The upgrade runs while the ``migrations`` row of a listed walk is pending; once every one is
executed it is done for good, since a row is never set pending again, and work a walk takes up later (an activity
restored below the analysis version) runs with the API open.
"""

import jasil.admin as jasil_admin
import jasil.profile as platform_profile
import jasil.providers as platform_providers

import core.config as core_config
import core.database as core_database
import core.job_queues as core_job_queues
import core.logger as core_logger
import core.scheduler as core_scheduler
import migrations.activity_merge as migrations_activity_merge
import migrations.activity_reprocess as migrations_activity_reprocess
import migrations.crud as migrations_crud
import migrations.schema as migrations_schema
import migrations.walk as migrations_walk

logger = core_logger.get_logger(__name__)

#: The walks that close the API until their row is executed, in the order they run; the status reports the first
#: one still pending.
WALKS_CLOSING_THE_API: tuple[migrations_walk.Walk, ...] = (
    migrations_activity_reprocess.WALK,
    migrations_activity_merge.WALK,
)


def _pending_walks() -> list[migrations_walk.Walk]:
    with core_database.SessionLocal() as db:
        pending = {migration.id for migration in migrations_crud.get_migrations_not_executed(db)}
    return [walk for walk in WALKS_CLOSING_THE_API if walk.migration_id in pending]


def is_in_progress() -> bool:
    """Return whether the upgrade runs.

    Returns:
        True while a walk that closes the API is not executed.
    """
    return bool(_pending_walks())


def read_status(state: platform_providers.StateProvider) -> migrations_schema.UpgradeStatus:
    """Return how far the upgrade is.

    Args:
        state: The platform state provider the walks keep their position in.

    Returns:
        The first pending walk that closes the API and what it has left; nothing in progress once none is pending.

    Raises:
        StateBackendUnavailableError: When the walk keeps its position in the state and the state is out of reach.
    """
    pending = _pending_walks()
    if not pending:
        return migrations_schema.UpgradeStatus(in_progress=False, step=None, remaining=None)
    walk = pending[0]
    return migrations_schema.UpgradeStatus(in_progress=True, step=walk.name, remaining=walk.remaining(state))


def _a_running_worker_serves(queue: str) -> bool:
    """Return whether a worker that is running, by its last heartbeat, serves a queue.

    Args:
        queue: The queue.

    Returns:
        True when a running worker serves every queue or names this one.
    """
    cursor = None
    while True:
        summary = jasil_admin.get_workers_summary(limit=500, cursor=cursor, hours=1)
        if any(
            worker.status == "running" and (worker.queues is None or queue in worker.queues)
            for worker in summary.workers
        ):
            return True
        if summary.next_cursor is None:
            return False
        cursor = summary.next_cursor


def report_an_upgrade_no_worker_runs() -> None:
    """Log an error while the upgrade keeps the API closed and no running worker serves the queue of its passes.

    With dedicated workers each pass is a job on the enrichment queue, and which queues a worker serves is its own
    ``JOBS_QUEUES``: the API learns it only from the workers that registered. The API's in-process worker serves
    every queue, so the check runs only when the workers are dedicated.
    """
    if core_config.settings.job_worker_mode is not platform_profile.JobWorkerMode.STANDALONE:
        return
    pending = _pending_walks()
    if not pending or _a_running_worker_serves(core_job_queues.ENRICHMENT):
        return
    logger.error(
        "The upgrade cannot finish and the API stays closed: no running worker serves the <queue> queue its passes "
        "run on. Start a worker with JOBS_QUEUES unset or naming it",
        extra=core_logger.context(queue=core_job_queues.ENRICHMENT, step=pending[0].name, console=True),
    )


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the hourly check that a running worker can finish the upgrade.

    Returns:
        The jobs to schedule.
    """
    return (
        core_scheduler.ScheduledJob(
            report_an_upgrade_no_worker_runs,
            60,
            "report an upgrade that no running worker can finish",
            lock_name="upgrade_worker_check",
        ),
    )
