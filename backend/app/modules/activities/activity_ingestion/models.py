"""SQLAlchemy ORM model for user-facing activity ingestion jobs."""

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

import modules.activities.activity_ingestion.constants as activity_ingestion_constants
from core.database import Base


class ActivityIngestionJob(Base):
    """One row per user-initiated import, tracked until it finishes.

    The *user-facing* half of an ingestion request: an uploaded file, or a
    provider refresh. Both return a job id immediately and do the work on a
    background worker, so the client polls this row instead of holding a request
    open for a parse or a provider round-trip.

    One table rather than one per kind because the caller's question is the same
    either way — did it finish, what did it create, why did it fail. Only how the
    activities are obtained differs, and that is what ``kind`` records.

    It deliberately does not reuse ``processing_jobs``: that table is the generic
    execution substrate (leases, attempts, backoff, ``last_error`` holding raw
    exception text) and is admin-only for good reason. This table is scoped to a
    user, carries only a sanitized error code, and survives the choice of
    executor — the contract is identical whether the work ran on the durable
    worker or on the in-process fallback.

    Attributes:
        id: Job identifier (UUID), returned to the client.
        user_id: Owner of the request; every read is filtered by it.
        kind: ``upload``, ``refresh`` or ``bulk_import``.
        idempotency_key: Client-supplied ``Idempotency-Key`` for an upload, unique
            per user and kind. A replayed request returns the original job
            instead of starting a second import. The key is released only when
            the job is ``completed``, recorded activity IDs and every one of
            those activities has been deleted; failed, unfinished and
            no-activity jobs keep it.
        request_fingerprint: SHA-256 of the bytes, and of the origin app if one was named, the key was first used with,
            so reusing a key for different content is rejected rather than
            silently answering with the wrong job.
        filename: Original client-supplied filename for an upload, or the dropped
            file's name for a bulk import, kept for display only and never used
            to build a filesystem path. Null for a refresh and for a bulk import of the user's server folder.
        staged_key: Storage key of the uploaded blob awaiting parsing, cleared
            once consumed. Null for a refresh.
        app_id: Reverse-domain name of the app that sent the activity, as the app claims it.
        app_name: The name the app gave itself; without an ``app_id``, the name of the API key.
        origin_app: Package name or bundle id of the app that recorded the activity, as the sender claims it.
        origin_name: Its readable name.
        import_source: For a bulk import, the archive format it reads
            (``generic`` or a provider export such as ``strava``).
        files_total: For a bulk import, how many importable files its archive holds.
        files_done: For a bulk import, files handled without error so far.
        files_failed: For a bulk import, files that could not be imported.
        files_skipped: For a bulk import, of ``files_done`` the files that added nothing because everything they
            hold was already stored.
        rows_unmatched: For a bulk import, the manifest rows of multisport groups that could not be placed on a leg.
        files_left_out: For a bulk import, files of its archive that hold no activity, such as a watch's daily
            monitoring files; ``files_total`` does not count them. NULL until the first batch has looked.
        gear_created: For a bulk import of an export that holds gear, the gear its gear step created; NULL until the
            step has run, as are the three counts below.
        gear_skipped: The rows of the export's gear files that created no gear.
        components_created: The gear components the step created.
        components_skipped: The rows of the export's components file that created no component.
        health_records: For a bulk import of an export that holds health records, what its health step did with each
            kind: ``kind``, ``created``, ``updated``, ``unchanged``, ``skipped`` and ``files_failed``; NULL until the
            step has run.
        failed_files: For a bulk import, the ``name`` and ``reason`` of the files that failed, in the order they failed,
            capped; ``reason`` is null for a failure recorded before reasons were.
        cursor: Where the job resumes: for a bulk import, the last archive member handled, so the
            next batch resumes after it; for a refresh, the ISO datetime the next chunk of its window
            starts at, null before the first chunk is done.
        provider: For a refresh, the one provider to sync; null syncs every linked
            provider.
        window_start: For a refresh, the start of the window to fetch; null means
            the default window ending when the job runs.
        window_end: For a refresh, the end of the window to fetch.
        status: Lifecycle state: pending, processing, deferred, completed, or failed.
        claim_token: Set to a fresh value by every claim; each later write by the claimant must name it, so a
            worker whose lease expired and whose job another worker claimed cannot write to the job.
        retry_after: When a deferred refresh runs again; set only while ``status`` is deferred.
        deferrals_without_progress: For a refresh, how many times in a row a rate limit deferred it since it last
            recorded a checkpoint; at core.sync_runner.MAX_DEFERRALS_WITHOUT_PROGRESS the next limit fails it.
        error_code: Stable, sanitized reason when ``status`` is failed.
        activity_ids: UUID strings of the activities created by the import, so the client can refresh
            exactly what changed instead of invalidating the whole feed.
        created_at: When the request was accepted.
        updated_at: When the job last changed state.
        completed_at: When the job reached a terminal state (completed/failed).
    """

    __tablename__ = "activity_ingestion_jobs"
    __table_args__ = (
        Index("idx_activity_ingestion_jobs_user_created", "user_id", "created_at"),
        # Scoped to the user and kind so one client's key cannot collide with
        # another's, nor an upload's with a future refresh's. Postgres treats
        # NULLs as distinct, so jobs without a key are unaffected.
        UniqueConstraint("user_id", "kind", "idempotency_key", name="uq_activity_ingestion_jobs_user_kind_idempotency"),
        # One bulk import running per user. The database decides it, so two
        # requests racing past the service's check cannot both start one.
        Index(
            "uq_activity_ingestion_jobs_user_active_bulk_import",
            "user_id",
            unique=True,
            postgresql_where=text("kind = 'bulk_import' AND completed_at IS NULL"),
            sqlite_where=text("kind = 'bulk_import' AND completed_at IS NULL"),
        ),
        # One date-range refresh open per user and provider, decided the same way. A default-window refresh
        # (no window_start) is not covered: the scheduled fan-out and the user's own refresh skip a user who has one.
        Index(
            "uq_activity_ingestion_jobs_user_provider_open_range_refresh",
            "user_id",
            "provider",
            unique=True,
            postgresql_where=text("kind = 'refresh' AND window_start IS NOT NULL AND completed_at IS NULL"),
            sqlite_where=text("kind = 'refresh' AND window_start IS NOT NULL AND completed_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        comment="Ingestion job identifier (UUIDv4)",
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User that owns the ingestion request",
    )
    kind: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="upload",
        server_default="upload",
        comment="upload | refresh | bulk_import",
    )
    idempotency_key: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Client-supplied Idempotency-Key for an upload; unique per user and kind",
    )
    request_fingerprint: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="SHA-256 of the bytes the idempotency key was first used with",
    )
    filename: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Original client filename for an upload, for display only",
    )
    staged_key: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="Storage key of the staged upload; cleared once consumed",
    )
    app_id: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Reverse-domain name of the app that sent the activity, as the app claims it",
    )
    app_name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="Name the app gave itself; without an app_id, the name of the API key"
    )
    origin_app: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Package name or bundle id of the app that recorded the activity, as the sender claims it",
    )
    origin_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="Readable name of the app that recorded the activity, as the sender claims it",
    )
    import_source: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="Archive format a bulk import reads (generic or a provider export)",
    )
    files_total: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Importable files in a bulk import's archive",
    )
    files_done: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Files a bulk import has imported so far",
    )
    files_failed: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Files a bulk import could not import",
    )
    files_skipped: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Of the files done, those that added nothing because everything in them was already stored",
    )
    rows_unmatched: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Manifest rows of multisport groups that could not be placed on a leg",
    )
    files_left_out: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Files of a bulk import's archive that hold no activity; NULL until its first batch has looked",
    )
    gear_created: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Gear a bulk import created from its export; NULL until its gear step has run",
    )
    gear_skipped: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Rows of the export's gear files that created no gear",
    )
    components_created: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Gear components a bulk import created from its export",
    )
    components_skipped: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Rows of the export's components file that created no component",
    )
    health_records: Mapped[list[dict[str, str | int]] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=True,
        comment="What a bulk import did with each kind of health record; NULL until its health step has run",
    )
    failed_files: Mapped[list[dict[str, str | None]] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=True,
        comment="Name and reason of the files a bulk import could not import, in order, capped",
    )
    cursor: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment=(
            "Where the job resumes: the last archive member a bulk import handled, or the ISO datetime "
            "the next chunk of a refresh's window starts at"
        ),
    )
    provider: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="Provider a refresh syncs; null syncs every linked provider",
    )
    window_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Start of the window a refresh fetches; null means the default window",
    )
    window_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="End of the window a refresh fetches",
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="pending",
        server_default="pending",
        comment="pending | processing | deferred | completed | failed",
    )
    claim_token: Mapped[uuid.UUID | None] = mapped_column(
        nullable=True,
        comment="Token of the latest claim; a claimant's writes must name it",
    )
    retry_after: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="When a deferred refresh runs again; a provider's rate limit clears then",
    )
    deferrals_without_progress: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="Rate-limit deferrals in a row since a refresh last recorded progress",
    )
    error_code: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="Sanitized failure reason when status is failed",
    )
    activity_ids: Mapped[list[str] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=True,
        comment="Ids of the activities the import created",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="When the request was accepted",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="When the job last changed state",
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="When the job reached a terminal state (completed/failed)",
    )


class ActivityIngestionJobItem(Base):
    """One activity, gear, gear component or health record a bulk import touched, and what it did to it.

    Written in the transaction that stores what it names, so an import that crashed and ran again still knows what it
    created. An import names a thing once, by the first thing it did to it. The row goes with the thing it names, so
    the rows of an import are what is left of it, and with the job, so an import can be undone for as long as its job
    is kept.

    Attributes:
        id: Primary key, a time-ordered UUID (version 7), so items are listed in the order they were imported.
        job_id: The bulk import.
        outcome: What the import did: ``created``, ``attached``, ``replaced`` or ``regrouped``.
        activity_id: The activity, a multisport activity rather than its legs; one of the six ids is set.
        gear_id: The gear.
        component_id: The gear component.
        health_steps_id: The steps record.
        health_weight_id: The weight record.
        health_sleep_id: The sleep record.
    """

    __tablename__ = "activity_ingestion_job_items"
    __table_args__ = (
        # The thing comes first, so the constraint also serves the cascade that deletes the row with it.
        UniqueConstraint("activity_id", "job_id", name="uq_activity_ingestion_job_items_activity_job"),
        UniqueConstraint("gear_id", "job_id", name="uq_activity_ingestion_job_items_gear_job"),
        UniqueConstraint("component_id", "job_id", name="uq_activity_ingestion_job_items_component_job"),
        UniqueConstraint("health_steps_id", "job_id", name="uq_activity_ingestion_job_items_health_steps_job"),
        UniqueConstraint("health_weight_id", "job_id", name="uq_activity_ingestion_job_items_health_weight_job"),
        UniqueConstraint("health_sleep_id", "job_id", name="uq_activity_ingestion_job_items_health_sleep_job"),
        Index("ix_activity_ingestion_job_items_job_id_id", "job_id", "id"),
        CheckConstraint(
            "num_nonnulls(activity_id, gear_id, component_id, health_steps_id, health_weight_id, health_sleep_id) = 1",
            name="ck_activity_ingestion_job_items_one_target",
        ),
        CheckConstraint(
            f"outcome IN {tuple(outcome.value for outcome in activity_ingestion_constants.ImportItemOutcome)}",
            name="ck_activity_ingestion_job_items_outcome",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activity_ingestion_jobs.id", ondelete="CASCADE"),
        nullable=False,
        comment="Bulk import that touched the item",
    )
    outcome: Mapped[str] = mapped_column(
        String(16), nullable=False, comment="created | attached | replaced | regrouped"
    )
    activity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("activities.id", ondelete="CASCADE"),
        nullable=True,
        comment="Activity the item names; one of the six ids is set",
    )
    gear_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("gear.id", ondelete="CASCADE"),
        nullable=True,
        comment="Gear the item names",
    )
    component_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("gear_components.id", ondelete="CASCADE"),
        nullable=True,
        comment="Gear component the item names",
    )
    health_steps_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("health_steps.id", ondelete="CASCADE"),
        nullable=True,
        comment="Steps record the item names",
    )
    health_weight_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("health_weight.id", ondelete="CASCADE"),
        nullable=True,
        comment="Weight record the item names",
    )
    health_sleep_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("health_sleep.id", ondelete="CASCADE"),
        nullable=True,
        comment="Sleep record the item names",
    )
