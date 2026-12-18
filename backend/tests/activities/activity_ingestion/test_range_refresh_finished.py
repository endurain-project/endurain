"""A date-range provider refresh says when it ended, and its job read says which range it syncs.

Every path that ends a range refresh publishes ``activity.range_refresh_finished`` in the transaction that records
the outcome, once, on both profiles: through the outbox when durable jobs are on and on the bus after the commit when
they are off. A refresh of the default window, an upload and a bulk import publish nothing.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

import jasil.jobs.registry as jobs_registry
import pytest
from jasil.events import Event
from sqlalchemy import update

import core.config as core_config
import core.exceptions as core_exceptions
import core.local_pool as core_local_pool
import core.sync_runner as core_sync_runner
import modules.activities.activity_ingestion.background as ingestion_background
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.activities.activity_ingestion.crud as ingestion_crud
import modules.activities.activity_ingestion.events as ingestion_events
import modules.activities.activity_ingestion.integration_service as ingestion_integration
import modules.activities.activity_ingestion.models as ingestion_models
import modules.activities.activity_ingestion.service as ingestion_service
import modules.activities.activity_ingestion.subscribers as ingestion_subscribers
from tests._factories.ingestion import all_jobs, queued_events, read_job, set_deferrals_without_progress, stage_job
from tests._helpers.pools import DrainedPool

_API = core_config.ROOT_PATH
_Kind = ingestion_constants.IngestionJobKind
_ErrorCode = ingestion_constants.IngestionJobErrorCode
_EVENT = ingestion_events.ACTIVITY_RANGE_REFRESH_FINISHED

_START = date(2026, 1, 1)
_END = date(2026, 1, 10)


@pytest.fixture
def me(make_signed_in):
    """A signed-in regular user."""
    return make_signed_in()


@pytest.fixture
def bus_published(platform, monkeypatch) -> Callable[[], list[dict]]:
    """The payloads of the events dispatched on the bus so far, on the profile without durable jobs.

    The in-process pool takes no job, so a test runs the job it queued itself.
    """
    monkeypatch.setattr(ingestion_background, "submit", lambda run, *args, **kwargs: None)
    received: list[Event] = []
    platform.events.subscribe(_EVENT, received.append)
    return lambda: [event.payload for event in received]


@pytest.fixture
def outbox_published(durable_jobs, committed_sessions) -> Callable[[], list[dict]]:
    """The payloads of the events staged in the outbox so far, on the durable profile."""
    jobs_registry.registry.register(_EVENT, "test.range_refresh_finished", lambda event: None)
    return lambda: [event.payload for event in queued_events(committed_sessions) if event.event_type == _EVENT]


@pytest.fixture(params=["bus", "outbox"])
def published(request) -> Callable[[], list[dict]]:
    """The payloads of the events published so far, on each profile in turn."""
    return request.getfixturevalue(f"{request.param}_published")


def _request_range(committed_sessions, storage, user_id: uuid.UUID, *, start: date = _START, end: date = _END):
    """Queue a range refresh of the stub provider the way a provider's route does."""
    with committed_sessions() as db:
        return ingestion_integration.request_range_sync("stub", user_id, start, end, storage, db)


def _expected(user_id: uuid.UUID, job_id: uuid.UUID, outcome: str, error_code: str | None) -> dict:
    return {
        "user_id": str(user_id),
        "job_id": str(job_id),
        "provider": "stub",
        "start_date": _START.isoformat(),
        "end_date": _END.isoformat(),
        "outcome": outcome,
        "error_code": error_code,
    }


class TestAJobReadNamesItsWindow:
    def test_a_range_refresh_carries_the_range_it_syncs(self, me, stub_provider, committed_sessions, storage):
        job = _request_range(committed_sessions, storage, me.user.id)

        assert job.window_start == datetime(2026, 1, 1, tzinfo=UTC)
        assert job.window_end == datetime.combine(_END, datetime.max.time(), tzinfo=UTC)
        with committed_sessions() as db:
            read = ingestion_crud.get_ingestion_job(job.id, me.user.id, db)
        assert read is not None
        assert (read.window_start, read.window_end) == (job.window_start, job.window_end)

    def test_the_job_route_carries_it_too(self, me, stub_provider, committed_sessions, storage):
        job = _request_range(committed_sessions, storage, me.user.id)

        body = me.client.get(f"{_API}/jobs/{job.id}").json()

        assert body["window_start"] == "2026-01-01T00:00:00Z"
        assert body["window_end"].startswith("2026-01-10T23:59:59")

    def test_a_default_refresh_has_no_window(self, me, committed_sessions):
        with committed_sessions() as db:
            job = stage_job(db, me.user.id, kind=_Kind.REFRESH)
            db.commit()

        body = me.client.get(f"{_API}/jobs/{job.id}").json()

        assert (job.window_start, job.window_end) == (None, None)
        assert (body["window_start"], body["window_end"]) == (None, None)

    @pytest.mark.parametrize("kind", [_Kind.UPLOAD, _Kind.BULK_IMPORT])
    def test_an_upload_and_a_bulk_import_have_no_window(self, me, committed_sessions, kind):
        with committed_sessions() as db:
            job = stage_job(db, me.user.id, kind=kind, staged_key="a")
            db.commit()

        body = me.client.get(f"{_API}/jobs/{job.id}").json()

        assert (body["window_start"], body["window_end"]) == (None, None)


class TestARangeRefreshThatEnds:
    def test_a_completed_one_is_published_once_with_the_days_the_user_asked_for(
        self, me, stub_provider, committed_sessions, storage, published
    ):
        stub_provider.link(me.user.id)
        job = _request_range(committed_sessions, storage, me.user.id)

        ingestion_service.run_refresh_job(job.id, storage)

        assert published() == [_expected(me.user.id, job.id, "succeeded", None)]

    def test_a_failed_one_is_published_once_with_its_error_code(
        self, me, stub_provider, committed_sessions, storage, published
    ):
        job = _request_range(committed_sessions, storage, me.user.id)

        ingestion_service.fail_ingestion_job(job.id, _ErrorCode.PROVIDER_UNAVAILABLE, storage)
        ingestion_service.fail_ingestion_job(job.id, _ErrorCode.PROCESSING_FAILED, storage)

        assert published() == [_expected(me.user.id, job.id, "failed", "provider_unavailable")]
        assert read_job(committed_sessions, job.id).error_code == "provider_unavailable"

    def test_one_given_up_at_a_rate_limit_is_published_once_with_too_many_requests(
        self, me, stub_provider, committed_sessions, storage, published
    ):
        stub_provider.link(me.user.id)
        job = _request_range(committed_sessions, storage, me.user.id)
        with committed_sessions() as db:
            set_deferrals_without_progress(db, job.id, core_sync_runner.MAX_DEFERRALS_WITHOUT_PROGRESS)
            db.commit()
        stub_provider.failure = core_exceptions.TooManyRequestsError(
            "limit",
            scope=core_exceptions.TooManyRequestsScope.PROVIDER,
            retry_at=datetime.now(UTC) + timedelta(hours=1),
        )

        ingestion_service.run_refresh_job(job.id, storage)

        assert published() == [_expected(me.user.id, job.id, "failed", "too_many_requests")]

    def test_one_the_sweep_fails_is_published_once(
        self, me, stub_provider, committed_sessions, storage, platform, published
    ):
        job = _request_range(committed_sessions, storage, me.user.id)
        with committed_sessions() as db:
            db.execute(
                update(ingestion_models.ActivityIngestionJob)
                .where(ingestion_models.ActivityIngestionJob.id == job.id)
                .values(updated_at=datetime.now(UTC) - timedelta(days=3))
            )
            db.commit()

        ingestion_service.fail_stale_ingestion_jobs(platform.clock, storage)
        ingestion_service.fail_stale_ingestion_jobs(platform.clock, storage)

        assert published() == [_expected(me.user.id, job.id, "failed", "processing_failed")]

    def test_one_the_runner_dead_lettered_is_published_once(
        self, me, stub_provider, committed_sessions, storage, published
    ):
        job = _request_range(committed_sessions, storage, me.user.id)
        event = Event(
            event_id=str(uuid.uuid4()),
            event_type="activity.refresh_requested",
            source="test",
            timestamp="2026-01-01T00:00:00+00:00",
            payload={"job_id": str(job.id)},
            retry_count=3,
            max_attempts=3,
        )

        ingestion_subscribers.on_refresh_requested_dead_letter(event, "lease expired")
        ingestion_subscribers.on_refresh_requested_dead_letter(event, "lease expired")

        assert published() == [_expected(me.user.id, job.id, "failed", "provider_unavailable")]

    def test_one_a_failing_provider_fails_on_the_pool_is_published_once(
        self, me, stub_provider, committed_sessions, storage, bus_published
    ):
        stub_provider.link(me.user.id)
        stub_provider.failure = RuntimeError("provider down")
        job = _request_range(committed_sessions, storage, me.user.id)

        with pytest.raises(core_exceptions.ProcessingError):
            ingestion_service.run_refresh_job(job.id, storage)

        assert bus_published() == [_expected(me.user.id, job.id, "failed", "provider_unavailable")]


class TestWhatPublishesNothing:
    def test_a_failure_a_durable_worker_retries_is_not_the_end(
        self, me, stub_provider, committed_sessions, storage, outbox_published
    ):
        stub_provider.link(me.user.id)
        stub_provider.failure = RuntimeError("provider down")
        job = _request_range(committed_sessions, storage, me.user.id)

        with pytest.raises(core_exceptions.ProcessingError):
            ingestion_service.run_refresh_job(job.id, storage)

        assert read_job(committed_sessions, job.id).completed_at is None
        assert outbox_published() == []

    def test_a_refresh_whose_claim_another_worker_took_is_not_ended_by_this_one(
        self, me, stub_provider, committed_sessions, storage, published
    ):
        stub_provider.link(me.user.id)
        job = _request_range(committed_sessions, storage, me.user.id)

        def take_over() -> None:
            with committed_sessions() as db:
                assert ingestion_crud.mark_processing(job.id, db, lease=timedelta(minutes=-5)) is not None
                db.commit()

        stub_provider.on_fetch = take_over

        ingestion_service.run_refresh_job(job.id, storage)

        assert read_job(committed_sessions, job.id).completed_at is None
        assert published() == []

    @pytest.mark.parametrize("outcome", ["complete", "fail", "sweep", "dead-letter"])
    def test_a_refresh_of_the_default_window_publishes_none(
        self, me, stub_provider, committed_sessions, storage, platform, published, outcome
    ):
        stub_provider.link(me.user.id)
        with committed_sessions() as db:
            job = stage_job(
                db,
                me.user.id,
                kind=_Kind.REFRESH,
                updated_at=datetime.now(UTC) - timedelta(days=3),
            )
            db.commit()

        if outcome == "complete":
            ingestion_service.run_refresh_job(job.id, storage)
        elif outcome == "fail":
            ingestion_service.fail_ingestion_job(job.id, _ErrorCode.PROVIDER_UNAVAILABLE, storage)
        elif outcome == "sweep":
            ingestion_service.fail_stale_ingestion_jobs(platform.clock, storage)
        else:
            ingestion_subscribers.on_refresh_requested_dead_letter(
                Event(
                    event_id=str(uuid.uuid4()),
                    event_type="activity.refresh_requested",
                    source="test",
                    timestamp="2026-01-01T00:00:00+00:00",
                    payload={"job_id": str(job.id)},
                    retry_count=3,
                    max_attempts=3,
                ),
                "lease expired",
            )

        assert read_job(committed_sessions, job.id).completed_at is not None
        assert published() == []

    @pytest.mark.parametrize("kind", [_Kind.UPLOAD, _Kind.BULK_IMPORT])
    def test_an_upload_and_a_bulk_import_publish_none(self, me, committed_sessions, storage, platform, published, kind):
        with committed_sessions() as db:
            job = stage_job(db, me.user.id, kind=kind, staged_key="a", updated_at=datetime.now(UTC) - timedelta(days=3))
            other = stage_job(db, me.user.id, kind=_Kind.UPLOAD, staged_key="b")
            db.commit()

        ingestion_service.fail_ingestion_job(other.id, _ErrorCode.INVALID_FILE, storage)
        ingestion_service.fail_stale_ingestion_jobs(platform.clock, storage)

        assert read_job(committed_sessions, job.id).status == "failed"
        assert published() == []


class _FillsAfterAdmission(DrainedPool):
    """A pool with room when a request is admitted that has none when the job is submitted."""

    def submit_waiting(self, wait_seconds, run, /, *args, **kwargs):
        raise core_local_pool.PoolFullError("full")


class TestARangeRefreshThePoolTurnsAwayAfterAcceptingIt:
    @pytest.fixture
    def turned_away(self, platform, monkeypatch) -> list[Event]:
        """The range-refresh-finished events dispatched on the bus, with a pool that fills after admission."""
        monkeypatch.setattr(ingestion_background, "_pool", _FillsAfterAdmission("test-fills-after-admission"))
        received: list[Event] = []
        platform.events.subscribe(_EVENT, received.append)
        return received

    def test_it_is_removed_without_an_event_a_hint_or_a_job_row(
        self, me, stub_provider, committed_sessions, storage, turned_away, hints
    ):
        with pytest.raises(core_local_pool.PoolFullError):
            _request_range(committed_sessions, storage, me.user.id)

        assert all_jobs(committed_sessions) == []
        assert turned_away == []
        assert hints == []

    def test_the_user_can_ask_for_the_same_range_again(
        self, me, stub_provider, committed_sessions, storage, turned_away, monkeypatch
    ):
        with pytest.raises(core_local_pool.PoolFullError):
            _request_range(committed_sessions, storage, me.user.id)
        roomy = DrainedPool("test-roomy")
        monkeypatch.setattr(ingestion_background, "_pool", roomy)

        job = _request_range(committed_sessions, storage, me.user.id)

        roomy.drain()
        assert read_job(committed_sessions, job.id).status == "completed"
        roomy.shutdown(wait=True)

    def test_the_default_refresh_request_answers_503_and_leaves_no_job(
        self, me, stub_provider, committed_sessions, turned_away
    ):
        response = me.client.post(f"{_API}/activities/refresh")

        assert response.status_code == 503
        assert all_jobs(committed_sessions) == []
