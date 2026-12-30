"""Shared-state plumbing for attempts that run off the request and that a browser polls.

A link attempt, a queued sync or an import may finish on another replica than the one that
accepted it, and is read back by polling. Each keeps a claim, which stops a second attempt for the
same subject, and a state, which the poll reads. Each attempt is a job with its own id, which
:class:`JobIndex` resolves for ``GET /jobs/{job_id}``. All of it lives in the platform ``StateProvider``
(in-process under ``local``, Redis under ``distributed``), so nothing about them is process-local.
"""

import json
import math
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from typing import NoReturn

from jasil.providers import StateBackendUnavailableError, StateProvider
from pydantic import BaseModel

import core.exceptions as core_exceptions
import core.job_status as core_job_status
import core.logger as core_logger

logger = core_logger.get_logger(__name__)

#: How many entries of a user's job index are read at a time when listing their jobs.
LIST_BATCH_SIZE = 50


#: Seconds a client is told to wait before retrying a request the state store could not serve.
RETRY_AFTER_SECONDS = 5


class StateUnavailableError(core_exceptions.ServiceUnavailableError):
    """Raised when the attempt state storage backend cannot be reached."""

    def __init__(self, detail: str | None = None) -> None:
        """Initialise the error with the ``Retry-After`` the client waits.

        Args:
            detail: Message returned to the client.
        """
        super().__init__(detail)
        self.headers = {"Retry-After": str(RETRY_AFTER_SECONDS)}


def raise_unavailable(operation: str, err: StateBackendUnavailableError) -> NoReturn:
    """Log a storage outage as a degraded path and re-raise it as a state error.

    Args:
        operation: Storage operation that failed.
        err: The provider outage error.

    Raises:
        StateUnavailableError: Always raised.
    """
    logger.warning(
        "Attempt state storage failed",
        extra=core_logger.context(operation=operation, error=type(err).__name__),
    )
    raise StateUnavailableError("State storage is unavailable") from err


def key(namespace: str, name: str, subject: str) -> str:
    """Build a storage key.

    Args:
        namespace: The feature that owns the entry, e.g. ``garmin``.
        name: What is stored, e.g. ``mfa:code``.
        subject: Who or what it belongs to, e.g. a user id.

    Returns:
        The storage key.
    """
    return f"endurain:{namespace}:{name}:{subject}"


class JobIndex:
    """Finds a job by its id, and lists the jobs a user started, newest first.

    Each job has its reference under its id, and its id in an ordered index of its owner's jobs, which
    ``GET /jobs`` walks a page at a time. Both are rewritten whenever the job's state is, with the state's
    lifetime, so a job is indexed exactly as long as its record lasts. The index orders a job by when it was
    created and, at the same instant, by its id, both descending.

    Attributes:
        _state: The platform state provider.
    """

    def __init__(self, state: StateProvider) -> None:
        """Initialize the index.

        Args:
            state: The platform state provider.
        """
        self._state = state

    @staticmethod
    def _ref_key(job_id: uuid.UUID) -> str:
        return key("jobs", "ref", str(job_id))

    @staticmethod
    def _owner_key(owner_id: uuid.UUID) -> str:
        return key("jobs", "owner", str(owner_id))

    def put(self, job: core_job_status.JobRef, ttl_seconds: int) -> None:
        """Index a job, or renew its entries with the job's latest reference.

        Args:
            job: The job's reference.
            ttl_seconds: How long the entries last; the lifetime of the job's state.

        Raises:
            StateBackendUnavailableError: When storage is unavailable; the caller decides whether that is fatal.
        """
        self._state.set(self._ref_key(job.id), job.model_dump_json().encode(), ttl_seconds=ttl_seconds)
        self._state.index_add(self._owner_key(job.owner_id), str(job.id), job.created_at.timestamp(), ttl_seconds)

    def remove(self, job: core_job_status.JobRef) -> None:
        """Drop a job's entries.

        Args:
            job: The job's reference.

        Raises:
            StateBackendUnavailableError: When storage is unavailable.
        """
        self._state.delete(self._ref_key(job.id))
        self._state.index_remove(self._owner_key(job.owner_id), str(job.id))

    def get(self, job_id: uuid.UUID) -> core_job_status.JobRef | None:
        """Read the reference a job id names.

        Args:
            job_id: The job's identifier.

        Returns:
            The reference, or None when no such job is indexed or its record has expired.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        try:
            value = self._state.get(self._ref_key(job_id))
        except StateBackendUnavailableError as err:
            raise_unavailable("read job reference", err)
        return core_job_status.JobRef.model_validate_json(value) if value is not None else None

    def iter_owned(
        self,
        owner_id: uuid.UUID,
        *,
        before: tuple[datetime, uuid.UUID] | None = None,
        batch_size: int = LIST_BATCH_SIZE,
    ) -> Iterator[core_job_status.JobRef]:
        """Walk the references of the jobs a user started whose records still last, newest first.

        The owner's index is read ``batch_size`` entries at a time, as the caller consumes them, so stopping
        early reads no more. A reference that expired between its entry and its read is skipped.

        Args:
            owner_id: The user who started the jobs.
            before: A ``(created_at, id)`` position; only the jobs listed after it are returned. None starts at
                the newest job.
            batch_size: How many index entries to read at a time.

        Yields:
            The references, newest first, and by descending id among jobs created at the same instant.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        owner_key = self._owner_key(owner_id)
        cursor = (before[0].timestamp(), str(before[1])) if before is not None else None
        while True:
            try:
                entries = self._state.index_range(owner_key, limit=batch_size, before=cursor)
                values = [self._state.get(self._ref_key(uuid.UUID(member))) for member, _score in entries]
            except StateBackendUnavailableError as err:
                raise_unavailable("list owned jobs", err)
            for value in values:
                if value is not None:
                    yield core_job_status.JobRef.model_validate_json(value)
            if len(entries) < batch_size:
                return
            member, score = entries[-1]
            cursor = (score, member)


class StoredJob(BaseModel):
    """A job's reference and the state its feature recorded, as one stored value.

    Attributes:
        job: The job's reference.
        state: The feature's own state model, as JSON.
    """

    job: core_job_status.JobRef
    state: dict[str, object]

    def state_json(self) -> bytes:
        """Return the feature's state as the JSON its model validates.

        Returns:
            The state, encoded.
        """
        return json.dumps(self.state).encode()


class AttemptStateStore:
    """A claim plus a polled state for one kind of attempt, each attempt a job with its own id.

    The claim holds the running job's id, so a refused second start can name the job to poll. The state holds
    the job's reference beside the feature's own fields, and :class:`JobIndex` finds it by id.

    Attributes:
        _state: The platform state provider.
        _namespace: The feature that owns the entries, in the storage keys.
        _name: Names this kind of attempt in the storage keys.
        _ttl_seconds: Lifetime of the claim, the state and the index entries. It must exceed the attempt's
            longest legitimate run, and each recorded progress renews the claim, so only a dead replica's claim
            runs out, which frees a retry.
        _index: The index the jobs are found by.
        _announce: Tells the owner's client that a job reached a final status, or made a change a record asks to
            announce, when the feature wires it.
    """

    def __init__(
        self,
        state: StateProvider,
        namespace: str,
        name: str,
        ttl_seconds: int,
        *,
        announce: Callable[[core_job_status.JobRef], None] | None = None,
    ) -> None:
        """Initialize the store.

        Args:
            state: The platform state provider.
            namespace: The feature that owns the entries, in the storage keys.
            name: Names this kind of attempt in the storage keys.
            ttl_seconds: Lifetime of the claim and the state.
            announce: Called with the job's reference when it reaches a final status, or a record asks for it, to
                tell the owner's client; the store holds no transport of its own.
        """
        self._state = state
        self._namespace = namespace
        self._name = name
        self._ttl_seconds = ttl_seconds
        self._index = JobIndex(state)
        self._announce = announce

    def _state_key(self, subject: str) -> str:
        return key(self._namespace, f"{self._name}:state", subject)

    def _claim_key(self, subject: str) -> str:
        return key(self._namespace, f"{self._name}:claim", subject)

    def _write(self, stored: StoredJob, ttl_seconds: int | None = None) -> None:
        ttl = self._ttl_seconds if ttl_seconds is None else ttl_seconds
        self._state.set(self._state_key(stored.job.subject), stored.model_dump_json().encode(), ttl_seconds=ttl)
        self._index.put(stored.job, ttl)

    def _read_stored(self, subject: str) -> StoredJob | None:
        value = self._state.get(self._state_key(subject))
        if value is None:
            return None
        return StoredJob.model_validate_json(value)

    def _running_job_id(self, subject: str) -> uuid.UUID | None:
        value = self._state.get(self._claim_key(subject))
        if value is None:
            return None
        job_id = uuid.UUID(value.decode())
        return job_id if self._index.get(job_id) is not None else None

    def begin(
        self, subject: str, initial: BaseModel, *, kind: str, owner_id: uuid.UUID, conflict: str
    ) -> core_job_status.JobRef:
        """Start an attempt as a new job unless one is still running.

        The claim is one atomic ``set_if_absent``, so two requests racing across replicas cannot both start. A
        finished attempt releases it.

        Args:
            subject: What the attempt is for.
            initial: The state to record once the claim is held.
            kind: What the job does, for its reference.
            owner_id: The user starting the job, who may read it.
            conflict: The detail of the error for an attempt already running.

        Returns:
            The new job's reference.

        Raises:
            JobAlreadyRunningError: When another attempt is in progress; it names that job when it can.
            StateUnavailableError: When storage is unavailable.
        """
        job = core_job_status.JobRef(
            id=uuid.uuid4(), kind=kind, owner_id=owner_id, subject=subject, created_at=datetime.now(UTC)
        )
        try:
            if not self._take(job, initial):
                raise core_exceptions.JobAlreadyRunningError(conflict, job_id=self._running_job_id(subject))
        except StateBackendUnavailableError as err:
            raise_unavailable(f"begin {self._namespace}:{self._name}", err)
        return job

    def restore(
        self, subject: str, job_id: uuid.UUID, state: BaseModel, *, kind: str, owner_id: uuid.UUID
    ) -> core_job_status.JobRef | None:
        """Take the claim again for a job whose claim and state expired, and record its state anew.

        For a job that is still running somewhere, such as a queued pass that waited longer than the store's
        lifetime. Nothing is taken while another attempt holds the claim or a state is recorded for the subject,
        whether a newer attempt's or a finished one's: either means this job was superseded. The job is indexed
        again under its own id, created now, so ``GET /jobs/{job_id}`` finds it again.

        Args:
            subject: What the attempt is for.
            job_id: The job whose claim expired.
            state: The state to record once the claim is held.
            kind: What the job does, for its reference.
            owner_id: The user who started the job, who may read it.

        Returns:
            The job's new reference, or None when another attempt holds the subject.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        job = core_job_status.JobRef(
            id=job_id, kind=kind, owner_id=owner_id, subject=subject, created_at=datetime.now(UTC)
        )
        try:
            if self._read_stored(subject) is not None or not self._take(job, state):
                return None
        except StateBackendUnavailableError as err:
            raise_unavailable(f"restore {self._namespace}:{self._name}", err)
        return job

    def _take(self, job: core_job_status.JobRef, state: BaseModel) -> bool:
        """Take a subject's claim for a job with one atomic ``set_if_absent`` and record its state.

        A state that cannot be written gives the claim back, so a failed start blocks nothing.

        Args:
            job: The job taking the claim.
            state: The state to record once the claim is held.

        Returns:
            True when the claim was taken, False when another attempt holds it.

        Raises:
            StateBackendUnavailableError: When storage is unavailable.
        """
        if not self._state.set_if_absent(self._claim_key(job.subject), str(job.id).encode(), self._ttl_seconds):
            return False
        try:
            self._write(StoredJob(job=job, state=state.model_dump(mode="json")))
        except StateBackendUnavailableError:
            self.release(job.subject)
            raise
        return True

    def release(self, subject: str) -> None:
        """Drop a claim, leaving it to expire when storage cannot be reached.

        Args:
            subject: What the attempt was for.
        """
        try:
            self._state.delete(self._claim_key(subject))
        except StateBackendUnavailableError as err:
            logger.warning(
                "Failed to release an attempt claim; it will expire",
                exc_info=err,
                extra=core_logger.context(namespace=self._namespace, name=self._name),
            )

    def discard(self, subject: str) -> None:
        """Drop an attempt's claim, state and job, for one that was refused before it started.

        Unlike :meth:`release`, nothing is left to report. Entries storage cannot reach are left to expire.

        Args:
            subject: What the attempt was for.
        """
        try:
            stored = self._read_stored(subject)
            self._state.delete(self._claim_key(subject))
            self._state.delete(self._state_key(subject))
            if stored is not None:
                self._index.remove(stored.job)
        except StateBackendUnavailableError as err:
            logger.warning(
                "Failed to discard an attempt; it will expire",
                exc_info=err,
                extra=core_logger.context(namespace=self._namespace, name=self._name),
            )

    def record(
        self,
        subject: str,
        job_id: uuid.UUID,
        state: BaseModel | Callable[[bytes], BaseModel | None],
        *,
        finished: bool,
        strict: bool = False,
        ttl_seconds: int | None = None,
        announce: bool = False,
    ) -> bool:
        """Record an attempt's progress or outcome, for the attempt that still owns the subject.

        An attempt owns its subject while the stored job and the claim are both its own. One whose claim
        expired and was followed by a newer attempt no longer does, and records nothing: it neither overwrites
        the newer attempt's state nor frees its claim.

        A finished attempt releases its claim and any other progress renews it, each only while the claim still
        holds this job's id, so an attempt superseded in between leaves the newer claim alone. A finished attempt
        stamps its job's ``finished_at`` and is announced; progress is announced only when ``announce`` asks. A
        failure to record is logged, not raised: the attempt itself must still finish, and the entries expire on
        their own. A state that a later decision depends on is recorded ``strict``, so losing it raises instead. An
        attempt whose job has expired has no job to record against: only its claim is kept or released.

        Args:
            subject: What the attempt is for.
            job_id: The job the caller is running.
            state: The new state, or a function that builds it from the job's current state (its JSON, as the
                feature's model validates it), so a change keeps what it does not name; one that returns None leaves
                the job as it is.
            finished: Whether the attempt is over.
            strict: Raise when the state cannot be recorded.
            ttl_seconds: How long the state, the job and a renewed claim last from now, when not the store's
                lifetime: for an attempt that waits longer than that before it runs again.
            announce: Announce an attempt that is not finished, for a change its client shows at once, such as a
                wait that starts or ends.

        Returns:
            True when the state was recorded.

        Raises:
            StateUnavailableError: When ``strict`` and storage is unavailable.
        """
        job: core_job_status.JobRef | None = None
        try:
            stored = self._read_stored(subject)
            claim = self._state.get(self._claim_key(subject))
            claim_value = str(job_id).encode()
            if (stored is not None and stored.job.id != job_id) or (claim is not None and claim != claim_value):
                logger.debug(
                    "A superseded attempt recorded nothing",
                    extra=core_logger.context(namespace=self._namespace, name=self._name, job_id=job_id),
                )
                return False
            if stored is None:
                logger.warning(
                    "An attempt has no job to record its state against",
                    extra=core_logger.context(namespace=self._namespace, name=self._name),
                )
            else:
                job = stored.job
                if finished and job.finished_at is None:
                    job = job.model_copy(update={"finished_at": datetime.now(UTC)})
                new_state = state if isinstance(state, BaseModel) else state(stored.state_json())
                if new_state is None:
                    return False
                self._write(StoredJob(job=job, state=new_state.model_dump(mode="json")), ttl_seconds)
            if finished:
                self._state.delete_if_equals(self._claim_key(subject), claim_value)
            elif job is not None:
                self._state.expire_if_equals(
                    self._claim_key(subject), claim_value, self._ttl_seconds if ttl_seconds is None else ttl_seconds
                )
        except StateBackendUnavailableError as err:
            if strict:
                raise_unavailable(f"record {self._namespace}:{self._name}", err)
            logger.warning(
                "Failed to record an attempt state",
                exc_info=err,
                extra=core_logger.context(namespace=self._namespace, name=self._name),
            )
            return False
        if (finished or announce) and job is not None and self._announce is not None:
            self._announce(job)
        return job is not None

    def read_stored(self, subject: str) -> StoredJob | None:
        """Read an attempt's job and recorded state.

        Args:
            subject: What the attempt is for.

        Returns:
            The job and its state, or None when none is recorded or it has expired.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        try:
            return self._read_stored(subject)
        except StateBackendUnavailableError as err:
            raise_unavailable(f"read {self._namespace}:{self._name}", err)

    def read(self, subject: str, *, job_id: uuid.UUID | None = None) -> bytes | None:
        """Read an attempt's recorded state.

        Args:
            subject: What the attempt is for.
            job_id: When given, read the state only while it belongs to this job.

        Returns:
            The feature's state as JSON, or None when none is recorded, it has expired or, with ``job_id``, it
            belongs to another job.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        stored = self.read_stored(subject)
        if stored is None or (job_id is not None and stored.job.id != job_id):
            return None
        return stored.state_json()

    def read_job(self, job: core_job_status.JobRef) -> StoredJob | None:
        """Read the record of the job a reference names.

        The record of a subject is replaced when its next job starts, so a reference to an earlier job reads
        as gone.

        Args:
            job: The job's reference, from :class:`JobIndex`.

        Returns:
            The job's current reference and state, or None when its record is gone or belongs to a later job.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        stored = self.read_stored(job.subject)
        return stored if stored is not None and stored.job.id == job.id else None


class SyncState(BaseModel):
    """The recorded state of one queued sync.

    Every field but ``status`` has a default, so a sync that records only its status, and a state stored before the
    other fields existed, read the same.

    Attributes:
        status: Where the sync is.
        start_date: First day of the range a ranged sync covers; set when it begins, never changed.
        end_date: Last day of that range, inclusive; set when it begins, never changed.
        cursor: The first day a ranged sync has still to fetch; ``None`` until a part of the range is done.
        retry_at: When a sync deferred by a rate limit runs again; ``None`` unless it waits for one.
        deferrals_without_progress: How many times in a row the sync was deferred without its cursor moving.
        error_code: Why the sync failed, when it records a reason; ``None`` unless ``status`` is ``failed``.
    """

    status: core_job_status.JobState
    start_date: date | None = None
    end_date: date | None = None
    cursor: date | None = None
    retry_at: datetime | None = None
    deferrals_without_progress: int = 0
    error_code: str | None = None


#: Lifetime of a queued sync's claim and state: longer than any sync takes, shorter than a stuck claim should
#: block the user.
SYNC_TTL_SECONDS = 30 * 60


class SyncStateStore:
    """The claim and polled state of a feature's queued syncs, one running per user and kind.

    A sync is accepted with 202 and runs on a worker, possibly on another replica. Each sync is a job with its
    own id, read at ``GET /jobs/{job_id}``, and its claim keeps a user from queueing the same kind of sync twice.
    Every write of a sync starts from the state its job has recorded and changes only what it names, so a ranged
    sync keeps its range, cursor and deferral count across its status changes. A sync deferred by a rate limit, or
    whose next pass a full in-process pool handed over, is also listed in an index of its kind, ordered by when it
    runs again, which a redispatch walks.
    A feature subclasses this to fix its namespace, lifetime and job kinds.

    Attributes:
        _state: The platform state provider.
        _namespace: The feature that owns the syncs, in the storage keys.
        _ttl_seconds: How long a sync's claim and state last after each write; a deferral keeps them, and its list
            entry, that long past when the sync runs again.
        _attempts: The claim and state storage for the feature's syncs.
        _job_kind: The job kind of each sync kind.
    """

    def __init__(
        self,
        state: StateProvider,
        namespace: str,
        ttl_seconds: int = SYNC_TTL_SECONDS,
        *,
        job_kind: Callable[[str], str],
        announce: Callable[[core_job_status.JobRef], None] | None = None,
    ) -> None:
        """Initialize the store.

        Args:
            state: The platform state provider.
            namespace: The feature that owns the syncs, in the storage keys.
            ttl_seconds: How long a sync's claim and state last.
            job_kind: Returns the job kind of a sync kind, e.g. ``garmin_sync_gear`` for ``gear``.
            announce: Called with the job's reference when a sync reaches a final status, is deferred or is queued
                again by the redispatch, to tell the owner's client; the store holds no transport of its own.
        """
        self._state = state
        self._namespace = namespace
        self._ttl_seconds = ttl_seconds
        self._attempts = AttemptStateStore(state, namespace, "sync", ttl_seconds, announce=announce)
        self._job_kind = job_kind

    @staticmethod
    def _subject(user_id: uuid.UUID, kind: str) -> str:
        return f"{user_id}:{kind}"

    def _deferred_key(self, kind: str) -> str:
        return key(self._namespace, "sync_deferred", kind)

    def begin(
        self,
        user_id: uuid.UUID,
        kind: str,
        *,
        conflict: str,
        owner_id: uuid.UUID | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> core_job_status.JobRef:
        """Record a sync as a queued job unless one of this kind is still pending.

        Args:
            user_id: The user to sync.
            kind: What the sync does.
            conflict: The detail of the error for a sync already pending.
            owner_id: The user who asked for the sync and may read it, when not ``user_id`` itself.
            start_date: First day of the range, for a sync that covers one.
            end_date: Last day of the range, inclusive, for a sync that covers one.

        Returns:
            The new job's reference.

        Raises:
            JobAlreadyRunningError: When a sync of this kind is already pending.
            StateUnavailableError: When storage is unavailable.
        """
        return self._attempts.begin(
            self._subject(user_id, kind),
            SyncState(status=core_job_status.JobState.QUEUED, start_date=start_date, end_date=end_date),
            kind=self._job_kind(kind),
            owner_id=user_id if owner_id is None else owner_id,
            conflict=conflict,
        )

    def restore(
        self, user_id: uuid.UUID, kind: str, *, job_id: uuid.UUID, start_date: date, end_date: date
    ) -> SyncState | None:
        """Take a ranged sync's claim again, as the same job, once its claim and state have expired.

        For a pass that waited in a queue longer than the store's lifetime. The state is recorded ``RUNNING``, for
        the pass that restores it, with the range it was queued with and no cursor, so the pass starts again at the
        first day; the job is owned by the user it syncs, as :meth:`begin` records it by default. Nothing is taken
        when another sync of the kind holds the claim or has a state recorded: this one was superseded.

        Args:
            user_id: The user being synced.
            kind: What the sync does.
            job_id: The job whose state expired.
            start_date: First day of the range the sync was queued with.
            end_date: Last day of that range, inclusive.

        Returns:
            The restored state, or None when another sync of the kind holds it.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        state = SyncState(status=core_job_status.JobState.RUNNING, start_date=start_date, end_date=end_date)
        job = self._attempts.restore(
            self._subject(user_id, kind), job_id, state, kind=self._job_kind(kind), owner_id=user_id
        )
        return state if job is not None else None

    def set_status(
        self,
        user_id: uuid.UUID,
        kind: str,
        status: core_job_status.JobState,
        *,
        job_id: uuid.UUID,
        cursor: date | None = None,
        error_code: str | None = None,
        announce: bool = False,
    ) -> None:
        """Record a sync's progress or outcome; a finished sync frees the claim.

        The rest of the job's state is kept: a new ``cursor`` replaces the old one and, when it moved, restarts the
        deferral count, and a wait for a rate limit ends. A sync that a newer one has superseded records nothing. A
        finished sync is announced to its client, and so is progress with ``announce``; a checkpoint is not.

        Args:
            user_id: The user being synced.
            kind: What the sync does.
            status: The new status.
            job_id: The job the caller is running.
            cursor: The first day a ranged sync has still to fetch, once a part of its range is done.
            error_code: Why the sync failed, when ``status`` is ``FAILED`` and the feature records a reason.
            announce: Announce a change that does not finish the sync.
        """

        def change(current: bytes) -> SyncState:
            state = SyncState.model_validate_json(current)
            moved = cursor is not None and cursor != state.cursor
            return SyncState.model_validate(
                {
                    **state.model_dump(),
                    "status": status,
                    "cursor": cursor if cursor is not None else state.cursor,
                    "retry_at": None,
                    "deferrals_without_progress": 0 if moved else state.deferrals_without_progress,
                    "error_code": error_code,
                }
            )

        self._attempts.record(
            self._subject(user_id, kind),
            job_id,
            change,
            finished=status in core_job_status.TERMINAL_STATES,
            announce=announce,
        )

    def defer(
        self,
        user_id: uuid.UUID,
        kind: str,
        *,
        job_id: uuid.UUID,
        retry_at: datetime | None,
        now: datetime,
        counted: bool = True,
    ) -> None:
        """Leave a sync queued until a rate limit clears, keeping its claim, and list it for the redispatch.

        Both writes are strict: a deferral that is lost would leave the sync running, its claim held and nothing
        to run it again until the claim expires. The claim, the state and the deferral entry last until
        ``retry_at`` and a full lifetime after it, so a redispatch that runs late still finds the sync. A sync
        deferred without a ``retry_at`` (a pass the in-process pool had no room for) waits for no rate limit: it is
        listed as due ``now`` and its state shows no wait, so a client does not report one. The job is announced, so
        its client shows the change at once.

        Args:
            user_id: The user being synced.
            kind: What the sync does.
            job_id: The job the caller is running.
            retry_at: When the sync may run again once a rate limit clears, or None when it waits for none.
            now: The current time, on the clock the state expires its entries by.
            counted: Whether this deferral counts as one without progress; a redispatch that could not queue the
                sync puts its wait back without counting it.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """

        def change(current: bytes) -> SyncState:
            state = SyncState.model_validate_json(current)
            return SyncState.model_validate(
                {
                    **state.model_dump(),
                    "status": core_job_status.JobState.QUEUED,
                    "retry_at": retry_at,
                    "deferrals_without_progress": state.deferrals_without_progress + (1 if counted else 0),
                    "error_code": None,
                }
            )

        due_at = now if retry_at is None else retry_at
        ttl_seconds = self._ttl_seconds + max(0, math.ceil((due_at - now).total_seconds()))
        self._attempts.record(
            self._subject(user_id, kind),
            job_id,
            change,
            finished=False,
            strict=True,
            ttl_seconds=ttl_seconds,
            announce=True,
        )
        try:
            self._state.index_add(self._deferred_key(kind), f"{user_id}|{job_id}", due_at.timestamp(), ttl_seconds)
        except StateBackendUnavailableError as err:
            raise_unavailable(f"defer {self._namespace}:sync", err)

    def end_wait(self, user_id: uuid.UUID, kind: str, *, job_id: uuid.UUID, waiting: SyncState) -> bool:
        """End a sync's wait for the redispatch, which queues it again, and announce it.

        The state is compared as it is written, so a sync that a second delivery of its job started, or deferred
        anew, since the caller read it keeps the state of that run.

        Args:
            user_id: The user being synced.
            kind: What the sync does.
            job_id: The deferred job.
            waiting: The state the caller read, queued and waiting.

        Returns:
            True when the wait ended; False when the sync no longer has that state or storage is unavailable.
        """

        def change(current: bytes) -> SyncState | None:
            if SyncState.model_validate_json(current) != waiting:
                return None
            return waiting.model_copy(update={"retry_at": None})

        return self._attempts.record(self._subject(user_id, kind), job_id, change, finished=False, announce=True)

    def list_deferred(self, kind: str) -> list[tuple[uuid.UUID, uuid.UUID, datetime]]:
        """List the syncs of a kind that wait for the redispatch, latest first.

        Args:
            kind: What the syncs do.

        Returns:
            Each deferred sync as ``(user id, job id, when it may run again)``.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        deferred: list[tuple[uuid.UUID, uuid.UUID, datetime]] = []
        before: tuple[float, str] | None = None
        while True:
            try:
                entries = self._state.index_range(self._deferred_key(kind), limit=LIST_BATCH_SIZE, before=before)
            except StateBackendUnavailableError as err:
                raise_unavailable(f"list deferred {self._namespace}:sync", err)
            for member, score in entries:
                user_id, job_id = member.split("|")
                deferred.append((uuid.UUID(user_id), uuid.UUID(job_id), datetime.fromtimestamp(score, UTC)))
            if len(entries) < LIST_BATCH_SIZE:
                return deferred
            member, score = entries[-1]
            before = (score, member)

    def remove_deferred(self, user_id: uuid.UUID, kind: str, *, job_id: uuid.UUID) -> None:
        """Take a sync off the list of those that wait for the redispatch.

        Args:
            user_id: The user being synced.
            kind: What the sync does.
            job_id: The deferred job.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        try:
            self._state.index_remove(self._deferred_key(kind), f"{user_id}|{job_id}")
        except StateBackendUnavailableError as err:
            raise_unavailable(f"remove deferred {self._namespace}:sync", err)

    def discard(self, user_id: uuid.UUID, kind: str) -> None:
        """Drop a sync's claim, state and job, for one that was called off.

        Unlike a finished sync, nothing is left to report.

        Args:
            user_id: The user being synced.
            kind: What the sync does.
        """
        self._attempts.discard(self._subject(user_id, kind))

    def get(self, user_id: uuid.UUID, kind: str, *, job_id: uuid.UUID | None = None) -> SyncState | None:
        """Read a sync's state.

        Args:
            user_id: The user being synced.
            kind: What the sync does.
            job_id: When given, read the state only while it belongs to this job.

        Returns:
            The state, or None when none is recorded, it has expired or, with ``job_id``, it belongs to another job.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        value = self._attempts.read(self._subject(user_id, kind), job_id=job_id)
        return SyncState.model_validate_json(value) if value is not None else None

    def pending_job_id(self, user_id: uuid.UUID, kind: str) -> uuid.UUID | None:
        """Name the sync of a kind that is still pending for a user.

        A sync waiting for a rate limit is pending: it is queued with a ``retry_at``.

        Args:
            user_id: The user being synced.
            kind: What the sync does.

        Returns:
            The pending sync's job id, or None when none is queued or running, or its state has expired.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        stored = self._attempts.read_stored(self._subject(user_id, kind))
        if stored is None:
            return None
        state = SyncState.model_validate_json(stored.state_json())
        return stored.job.id if state.status in core_job_status.PENDING_STATES else None

    def is_over(self, user_id: uuid.UUID, kind: str, *, job_id: uuid.UUID) -> bool:
        """Tell whether a sync finished, was called off or was superseded by a newer one.

        A sync whose state expired with no newer one recorded is not over: what it was asked to do still holds.

        Args:
            user_id: The user being synced.
            kind: What the sync does.
            job_id: The job asked about.

        Returns:
            True when the job has nothing more to do.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        stored = self._attempts.read_stored(self._subject(user_id, kind))
        if stored is None:
            return False
        state = SyncState.model_validate_json(stored.state_json())
        return stored.job.id != job_id or state.status in core_job_status.TERMINAL_STATES

    def read_job(self, job: core_job_status.JobRef) -> tuple[core_job_status.JobRef, SyncState] | None:
        """Read the sync a job reference names.

        Args:
            job: The job's reference, from :class:`JobIndex`.

        Returns:
            The job's current reference and state, or None when its record is gone or belongs to a later sync.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        stored = self._attempts.read_job(job)
        return (stored.job, SyncState.model_validate_json(stored.state_json())) if stored is not None else None

    def close_pending(self, user_id: uuid.UUID, kind: str, *, job_id: uuid.UUID) -> bool:
        """Fail a sync that is still pending, so the user can queue another.

        For a sync the runner gave up on, however its last attempt ended, or one that is called off. A sync that
        already finished, whose state has expired, or that a newer sync has superseded is left as it is.

        Args:
            user_id: The user being synced.
            kind: What the sync does.
            job_id: The job to close.

        Returns:
            True when a pending sync was closed.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        state = self.get(user_id, kind, job_id=job_id)
        if state is None or state.status not in core_job_status.PENDING_STATES:
            return False
        self.set_status(user_id, kind, core_job_status.JobState.FAILED, job_id=job_id)
        return True
