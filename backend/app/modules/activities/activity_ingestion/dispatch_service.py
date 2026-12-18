"""The one place ingestion decides how a queued job gets run.

Two deployment profiles exist, and which one is active is a fact about the
deployment, not about a request:

* **Durable** (``JOBS_ENABLED``): the job is staged in the transactional outbox
  with the job row and a worker claims it. A failed attempt is retried and
  dead-lettered by the worker, so the job body only has to raise.
* **Local** (default): there is no worker. The job row is committed and the same
  job body runs on the in-process pool in :mod:`.background`. Nothing retries it,
  so a failure has to leave the job in a terminal state itself.

``service`` states *what* is queued and calls these three functions; it does not
read the setting. The job bodies are identical in both profiles.
"""

import time
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy.orm import Session

import core.config as core_config
import core.logger as core_logger
import modules.activities.activity_ingestion.background as activity_ingestion_background

logger = core_logger.get_logger(__name__)


def worker_retries() -> bool:
    """Return whether a durable worker retries a job that raises.

    Returns:
        True on the durable profile; False when the in-process pool runs the job
        and nothing will retry it.
    """
    return core_config.settings.JOBS_ENABLED


def pass_deadline() -> float | None:
    """Return when a pass of long work must stop and hand over to the next one.

    Returns:
        A ``time.monotonic()`` instant a fraction of the job lease away (``core.config.durable_pass_seconds``), so
        a pass ends before its lease does; ``None`` when nothing re-queues a pass (the in-process pool), so it runs
        to the end.
    """
    if not worker_retries():
        return None
    return time.monotonic() + core_config.durable_pass_seconds()


def pool_owns_jobs() -> bool:
    """Return whether this process's in-process pool is the only place queued jobs run.

    Jobs the pool held are gone once the process restarts. That is not true with a durable worker
    (its lease protects the job) nor with several web workers (a sibling's pool still holds its own).

    Returns:
        True on the local profile with a single web worker.
    """
    return not worker_retries() and core_config.settings.WEB_WORKERS == 1


def claim_lease() -> timedelta:
    """Return how long a ``processing`` claim stays valid without being touched.

    Returns:
        ``JOBS_LEASE_SECONDS``: a job last touched longer ago than the lease has
        been requeued by the runner, so its previous owner is presumed gone. The
        age is measured against the database clock (see
        :func:`activity_ingestion_crud.mark_processing`), never a replica's own.
    """
    return timedelta(seconds=core_config.settings.JOBS_LEASE_SECONDS)


def commit_or_publish(db: Session, *, publish: Callable[[Callable[[], None]], None]) -> None:
    """Make a staged job row durable and, on the durable profile, hand it to the worker.

    Args:
        db: The session holding the staged job row(s).
        publish: Publishes the work event, given the commit callable the
            publisher must own so the outbox row commits with the job row. Not
            called on the local profile.
    """
    durable = worker_retries()
    logger.debug("Making a staged ingestion job durable", extra=core_logger.context(durable=durable))
    if durable:
        publish(db.commit)
    else:
        db.commit()


def require_capacity() -> None:
    """Refuse a request up front when the in-process pool is full and no worker would take its job.

    Call before staging anything or creating a job row, so a refusal leaves nothing behind.

    Raises:
        PoolFullError: On the local profile, when the pool holds its limit of jobs.
    """
    if not worker_retries():
        activity_ingestion_background.require_capacity()


def require_node_capacity() -> None:
    """Refuse a request up front when the in-process pool is full, whatever the profile.

    For work that runs on this node even with durable jobs (see :func:`run_on_this_node`).

    Raises:
        PoolFullError: When the pool holds its limit of jobs.
    """
    activity_ingestion_background.require_capacity()


def run_in_background[**P](run: Callable[P, object], /, *args: P.args, **kwargs: P.kwargs) -> None:
    """Run a job body on the in-process pool, unless a durable worker will.

    Call after the job row is committed.

    Args:
        run: The job body.
        *args: Arguments for the job body.
        **kwargs: Keyword arguments for the job body.
    """
    if not worker_retries():
        activity_ingestion_background.submit(run, *args, **kwargs)


def run_in_background_waiting[**P](
    wait_seconds: float, run: Callable[P, object], /, *args: P.args, **kwargs: P.kwargs
) -> None:
    """Run a job body on the in-process pool, waiting for a slot, unless a durable worker will run it.

    For scheduled fan-out, which must not drop the jobs a full pool would refuse. Call after the job row
    is committed, and with no database session open: the wait can last minutes.

    Args:
        wait_seconds: How long to wait for a slot when the pool is full.
        run: The job body.
        *args: Arguments for the job body.
        **kwargs: Keyword arguments for the job body.

    Raises:
        PoolFullError: When the pool stayed full for the whole wait.
    """
    if not worker_retries():
        activity_ingestion_background.submit_waiting(wait_seconds, run, *args, **kwargs)


def run_next_pass_in_background[**P](run: Callable[P, object], /, *args: P.args, **kwargs: P.kwargs) -> bool:
    """Queue the next pass of a job on the in-process pool, behind the jobs queued meanwhile.

    For a job body running on that pool whose pass stopped at its budget with work left.

    Args:
        run: The job body.
        *args: Arguments for the job body.
        **kwargs: Keyword arguments for the job body.

    Returns:
        True when the pool took the pass, False when it is shutting down.

    Raises:
        PoolFullError: When the pool holds its limit of jobs.
    """
    return activity_ingestion_background.submit_if_running(run, *args, **kwargs) is not None


def run_on_this_node[**P](run: Callable[P, object], /, *args: P.args, **kwargs: P.kwargs) -> None:
    """Run node-bound work on the in-process pool, whatever the profile.

    For work that needs something only this process can see — a folder the user
    dropped files into — so a durable worker on another node could not do it.

    Args:
        run: The job body.
        *args: Arguments for the job body.
        **kwargs: Keyword arguments for the job body.
    """
    activity_ingestion_background.submit(run, *args, **kwargs)
