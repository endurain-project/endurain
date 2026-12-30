"""A provider refresh pulls a user's linked providers through the real route, pool and pipeline.

The provider is the one thing not ours: a stub registered with ingestion that hands over real GPX files, so everything
after it (the pipeline, the stored activities, the job rows, the pool) is the production code.
"""

import logging
import threading
import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, update

import core.config as core_config
import core.exceptions as core_exceptions
import core.local_pool as core_local_pool
import core.sync_range as core_sync_range
import core.sync_runner as core_sync_runner
import modules.activities.activity_ingestion.background as ingestion_background
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.activities.activity_ingestion.crud as ingestion_crud
import modules.activities.activity_ingestion.integration_service as ingestion_integration
import modules.activities.activity_ingestion.models as ingestion_models
import modules.activities.activity_ingestion.provider_registry as ingestion_provider_registry
import modules.activities.activity_ingestion.service as ingestion_service
from tests._factories.garmin import activity_gpx
from tests._factories.ingestion import (
    StubProvider,
    activities_of,
    all_jobs,
    database_now,
    queued_events,
    read_job,
    set_deferrals_without_progress,
    stage_job,
)
from tests._factories.users import limit_account, make_user
from tests._helpers import database as test_database
from tests._helpers.pools import DrainedPool

_API = core_config.ROOT_PATH
_JOBS = f"{_API}/jobs"
_Kind = ingestion_constants.IngestionJobKind
_ErrorCode = ingestion_constants.IngestionJobErrorCode


@pytest.fixture
def me(make_signed_in):
    """A signed-in regular user."""
    return make_signed_in()


def _refresh(user):
    return user.client.post(f"{_API}/activities/refresh")


def _state(user, response) -> dict:
    return user.client.get(f"{_JOBS}/{response.json()['id']}").json()


def _rate_limited(retry_at: datetime | None) -> core_exceptions.TooManyRequestsError:
    return core_exceptions.TooManyRequestsError(
        "Provider rate limit", scope=core_exceptions.TooManyRequestsScope.PROVIDER, retry_at=retry_at
    )


class TestARefreshRequest:
    def test_the_job_is_visible_as_running_while_the_provider_is_being_asked(
        self, me, stub_provider, pool, committed_sessions
    ):
        seen: list[str] = []
        stub_provider.on_fetch = lambda: seen.append(all_jobs(committed_sessions)[0].status)
        stub_provider.link(me.user.id)

        _refresh(me)
        pool.drain()

        assert seen == ["processing"]

    def test_stores_what_the_linked_provider_hands_over_and_records_it_on_the_job(
        self, me, stub_provider, pool, committed_sessions
    ):
        stub_provider.link(me.user.id, activity_gpx(name="Morning Run"))

        response = _refresh(me)
        pool.drain()

        assert response.status_code == 202
        state = _state(me, response)
        assert (state["kind"], state["status"], state["error_code"]) == ("activity_refresh", "succeeded", None)
        (activity,) = activities_of(committed_sessions, me.user.id)
        assert state["activity_ids"] == [str(activity.id)]

    def test_syncs_the_last_day_when_it_names_no_window(self, me, stub_provider, pool):
        stub_provider.link(me.user.id)

        _refresh(me)
        pool.drain()

        ((user_id, start, end),) = stub_provider.calls
        assert user_id == me.user.id
        assert end - start == timedelta(days=1)
        assert abs((end - datetime.now(UTC)).total_seconds()) < 60

    def test_finding_nothing_new_is_a_success(self, me, stub_provider, pool):
        stub_provider.link(me.user.id)

        response = _refresh(me)
        pool.drain()

        state = _state(me, response)
        assert (state["status"], state["activity_ids"]) == ("succeeded", [])

    def test_a_user_who_linked_nothing_gets_an_empty_success(self, me, providers, pool):
        response = _refresh(me)
        pool.drain()

        assert _state(me, response)["status"] == "succeeded"

    def test_only_syncs_the_requesting_users_provider_account(self, me, make_signed_in, stub_provider, pool):
        other = make_signed_in()
        stub_provider.link(me.user.id)
        stub_provider.link(other.user.id, activity_gpx())

        _refresh(me)
        pool.drain()

        assert [user_id for user_id, _start, _end in stub_provider.calls] == [me.user.id]

    def test_tells_the_owner_when_the_sync_finished(self, me, stub_provider, pool, hints):
        stub_provider.link(me.user.id)

        _refresh(me)
        pool.drain()

        assert [hint["message"] for _key, hint in hints] == ["JOB_STATUS_CHANGED"]


class TestAProviderThatIsRateLimited:
    def test_defers_the_job_until_the_limit_clears_instead_of_failing_it(
        self, me, stub_provider, pool, committed_sessions, hints
    ):
        retry_at = datetime.now(UTC) + timedelta(hours=2)
        stub_provider.link(me.user.id)
        stub_provider.failure = _rate_limited(retry_at)

        response = _refresh(me)
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert row.status == "deferred"
        assert abs((row.retry_after - retry_at).total_seconds()) < 1
        assert (row.error_code, row.completed_at) == (None, None)
        assert _state(me, response)["status"] == "queued"
        assert [hint["message"] for _key, hint in hints] == ["JOB_STATUS_CHANGED"], "a deferral is told once"

    def test_tells_the_client_when_the_deferred_job_runs_again(self, me, stub_provider, pool, committed_sessions):
        # The wait the provider asks for is counted from the database clock, which decides when the job runs.
        with committed_sessions() as db:
            database_before = database_now(db)
        app_before = datetime.now(UTC)
        retry_at = app_before + timedelta(hours=2)
        stub_provider.link(me.user.id)
        stub_provider.failure = _rate_limited(retry_at)

        response = _refresh(me)
        pool.drain()
        app_after = datetime.now(UTC)
        with committed_sessions() as db:
            database_after = database_now(db)

        reported = datetime.fromisoformat(_state(me, response)["retry_after"])
        assert database_before + timedelta(hours=2) - (app_after - app_before) <= reported
        assert reported <= database_after + timedelta(hours=2)

    def test_waits_a_default_while_when_the_limit_has_no_known_end(self, me, stub_provider, pool, committed_sessions):
        stub_provider.link(me.user.id)
        stub_provider.failure = _rate_limited(None)

        response = _refresh(me)
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        wait = row.retry_after - datetime.now(UTC)
        assert row.status == "deferred"
        assert timedelta(minutes=14) < wait <= timedelta(minutes=15)

    def test_waits_for_the_last_limit_to_clear_when_several_providers_are_limited(
        self, me, stub_provider, pool, committed_sessions
    ):
        early, late = datetime.now(UTC) + timedelta(hours=1), datetime.now(UTC) + timedelta(hours=3)
        stub_provider.link(me.user.id)
        stub_provider.failure = _rate_limited(early)
        second = StubProvider("second").register()
        second.link(me.user.id)
        second.failure = _rate_limited(late)

        response = _refresh(me)
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert abs((row.retry_after - late).total_seconds()) < 1

    def test_a_real_failure_wins_so_the_job_fails_instead_of_waiting(self, me, stub_provider, pool, committed_sessions):
        stub_provider.link(me.user.id)
        stub_provider.failure = _rate_limited(datetime.now(UTC) + timedelta(hours=1))
        broken = StubProvider("broken").register()
        broken.link(me.user.id)
        broken.failure = RuntimeError("provider is down")

        response = _refresh(me)
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code) == ("failed", _ErrorCode.PROVIDER_UNAVAILABLE.value)

    def test_the_other_providers_are_still_asked(self, me, stub_provider, pool, committed_sessions):
        stub_provider.link(me.user.id)
        stub_provider.failure = _rate_limited(datetime.now(UTC) + timedelta(hours=1))
        healthy = StubProvider("healthy").register()
        healthy.link(me.user.id, activity_gpx())

        _refresh(me)
        pool.drain()

        assert len(healthy.calls) == 1
        assert len(activities_of(committed_sessions, me.user.id)) == 1


class TestAProviderThatFails:
    def test_fails_the_job_since_nothing_will_retry_it(self, me, stub_provider, pool, committed_sessions, hints):
        stub_provider.link(me.user.id)
        stub_provider.failure = RuntimeError("provider is down")

        response = _refresh(me)
        pool.drain()

        state = _state(me, response)
        assert (state["status"], state["error_code"]) == ("failed", _ErrorCode.PROVIDER_UNAVAILABLE.value)
        assert [hint["message"] for _key, hint in hints] == ["JOB_STATUS_CHANGED"]

    def test_does_not_stop_the_other_providers(self, me, stub_provider, pool, committed_sessions):
        stub_provider.link(me.user.id)
        stub_provider.failure = RuntimeError("provider is down")
        healthy = StubProvider("healthy").register()
        healthy.link(me.user.id, activity_gpx())

        response = _refresh(me)
        pool.drain()

        assert len(activities_of(committed_sessions, me.user.id)) == 1
        assert _state(me, response)["status"] == "failed"


class TestARangeSyncOfOneProvider:
    def _request(self, db, user_id, start: date, end: date, provider: str = "stub"):
        return ingestion_integration.request_range_sync(
            provider, user_id, start, end, ingestion_integration.platform_runtime.get_active_platform().storage, db
        )

    def test_syncs_only_that_provider_over_the_whole_of_both_days(self, me, stub_provider, pool, committed_sessions):
        other = StubProvider("other").register()
        other.link(me.user.id)
        stub_provider.link(me.user.id)
        yesterday = datetime.now(UTC).date() - timedelta(days=1)
        start = yesterday - timedelta(days=3)

        with committed_sessions() as db:
            job = self._request(db, me.user.id, start, yesterday)
        pool.drain()

        row = read_job(committed_sessions, job.id)
        assert (row.kind, row.provider, row.status) == ("refresh", "stub", "completed")
        ((_user, window_start, window_end),) = stub_provider.calls
        assert window_start == datetime.combine(start, datetime.min.time(), tzinfo=UTC)
        assert window_end == datetime.combine(yesterday, datetime.max.time(), tzinfo=UTC)
        assert other.calls == []

    @pytest.mark.parametrize("zone", ["America/Los_Angeles", "Pacific/Auckland"])
    def test_the_days_of_a_range_are_the_users_days(
        self, make_signed_in, stub_provider, pool, committed_sessions, zone
    ):
        traveller = make_signed_in(timezone=zone)
        stub_provider.link(traveller.user.id)
        first, last = date(2026, 3, 1), date(2026, 4, 5)

        with committed_sessions() as db:
            job = self._request(db, traveller.user.id, first, last)
        pool.drain()

        (_, start, middle), (_, resumed, end) = stub_provider.calls
        assert start == datetime.combine(first, time.min, tzinfo=ZoneInfo(zone))
        assert end == datetime.combine(last, time.max, tzinfo=ZoneInfo(zone))
        assert middle == resumed == datetime.combine(first + timedelta(days=30), time.min, tzinfo=ZoneInfo(zone))
        # A provider that takes dates reads them off the window.
        assert (start.date(), end.date()) == (first, last)
        row = read_job(committed_sessions, job.id)
        assert (row.window_start.astimezone(UTC).date(), row.window_end.astimezone(UTC).date()) == (first, last)

    def test_a_provider_missing_from_this_process_fails_the_job_instead_of_completing_it_empty(
        self, me, providers, pool, committed_sessions
    ):
        yesterday = datetime.now(UTC).date() - timedelta(days=1)

        with committed_sessions() as db:
            job = self._request(db, me.user.id, yesterday, yesterday, provider="absent")
        pool.drain()

        assert read_job(committed_sessions, job.id).status == "failed"

    def test_a_second_open_range_is_refused_before_it_takes_a_pool_slot(
        self, me, stub_provider, pool, committed_sessions
    ):
        open_range = _stage_range(committed_sessions, me.user.id, days=3)

        with committed_sessions() as db, pytest.raises(core_exceptions.JobAlreadyRunningError) as refused:
            self._request(db, me.user.id, date(2026, 1, 1), date(2026, 1, 2))

        assert refused.value.job_id == open_range
        assert pool.futures == []
        assert [job.id for job in all_jobs(committed_sessions)] == [open_range]

    def test_a_range_ending_in_the_future_is_refused_before_a_job_exists(
        self, me, stub_provider, pool, committed_sessions
    ):
        tomorrow = datetime.now(UTC).date() + timedelta(days=2)

        with committed_sessions() as db, pytest.raises(core_exceptions.InvalidInputError):
            self._request(db, me.user.id, tomorrow, tomorrow)

        assert all_jobs(committed_sessions) == []

    def test_a_range_starting_before_the_floor_date_is_refused_before_a_job_exists(
        self, me, stub_provider, pool, committed_sessions
    ):
        before_the_floor = core_sync_runner.EARLIEST_SYNC_DATE - timedelta(days=1)
        end = datetime.now(UTC).date() - timedelta(days=1)

        with committed_sessions() as db, pytest.raises(core_exceptions.InvalidInputError, match="2000-01-01"):
            self._request(db, me.user.id, before_the_floor, end)

        assert all_jobs(committed_sessions) == []

    def test_a_range_starting_on_the_floor_date_is_queued(self, me, stub_provider, pool, committed_sessions):
        end = datetime.now(UTC).date() - timedelta(days=1)

        with committed_sessions() as db:
            self._request(db, me.user.id, core_sync_runner.EARLIEST_SYNC_DATE, end)

        assert len(all_jobs(committed_sessions)) == 1

    def test_a_multi_year_range_is_queued(self, me, stub_provider, pool, committed_sessions):
        end = datetime.now(UTC).date() - timedelta(days=1)

        with committed_sessions() as db:
            self._request(db, me.user.id, end - timedelta(days=5 * 366), end)

        assert len(all_jobs(committed_sessions)) == 1

    @pytest.mark.parametrize("detail_days", [0, 7])
    def test_an_account_that_may_import_in_bulk_reaches_everything_whatever_its_detail_days(
        self, me, stub_provider, pool, committed_sessions, detail_days
    ):
        limit_account(committed_sessions, me.user.id, bulk_import_allowed=True, activity_detail_days=detail_days)

        with committed_sessions() as db:
            self._request(db, me.user.id, core_sync_runner.EARLIEST_SYNC_DATE, datetime.now(UTC).date())

        assert len(all_jobs(committed_sessions)) == 1

    def test_detail_days_never_reach_before_the_floor_date(self, me, stub_provider, pool, committed_sessions):
        limit_account(committed_sessions, me.user.id, bulk_import_allowed=False, activity_detail_days=36500)
        floor = core_sync_runner.EARLIEST_SYNC_DATE

        with committed_sessions() as db, pytest.raises(core_exceptions.InvalidInputError, match=floor.isoformat()):
            self._request(db, me.user.id, floor - timedelta(days=1), datetime.now(UTC).date())

        assert all_jobs(committed_sessions) == []

    @pytest.mark.parametrize("days_before_the_first", [0, 1])
    @pytest.mark.parametrize(("detail_days", "reach"), [(0, core_sync_runner.LIMITED_SYNC_DAYS), (7, 7), (90, 90)])
    def test_an_account_that_may_not_import_in_bulk_can_reach_only_its_detail_days(
        self, me, stub_provider, pool, committed_sessions, days_before_the_first, detail_days, reach
    ):
        limit_account(committed_sessions, me.user.id, bulk_import_allowed=False, activity_detail_days=detail_days)
        today = datetime.now(UTC).date()
        first = today - timedelta(days=reach)

        with committed_sessions() as db:
            if days_before_the_first:
                with pytest.raises(core_exceptions.InvalidInputError, match=first.isoformat()):
                    self._request(db, me.user.id, first - timedelta(days=1), today)
            else:
                self._request(db, me.user.id, first, today)

        assert len(all_jobs(committed_sessions)) == 1 - days_before_the_first


class TestOneOpenRangeSyncPerProvider:
    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """The range jobs are staged for a worker, so none runs on the pool and every one stays open."""

    def _request(self, db, user_id, provider: str = "stub", *, days_back: int = 3):
        yesterday = datetime.now(UTC).date() - timedelta(days=1)
        return ingestion_integration.request_range_sync(
            provider,
            user_id,
            yesterday - timedelta(days=days_back),
            yesterday,
            ingestion_integration.platform_runtime.get_active_platform().storage,
            db,
        )

    def test_a_second_open_range_of_the_same_provider_is_refused_naming_the_first(
        self, me, stub_provider, committed_sessions
    ):
        with committed_sessions() as db:
            first = self._request(db, me.user.id)
        with committed_sessions() as db, pytest.raises(core_exceptions.JobAlreadyRunningError) as refused:
            self._request(db, me.user.id, days_back=10)

        assert refused.value.job_id == first.id
        assert [job.id for job in all_jobs(committed_sessions)] == [first.id]
        assert len(queued_events(committed_sessions)) == 1, "the refused request published nothing"

    def test_the_other_provider_is_accepted_while_one_is_open(self, me, stub_provider, committed_sessions):
        StubProvider("other").register()
        with committed_sessions() as db:
            self._request(db, me.user.id)
        with committed_sessions() as db:
            self._request(db, me.user.id, "other")

        assert sorted(job.provider for job in all_jobs(committed_sessions)) == ["other", "stub"]

    def test_another_user_is_not_blocked(self, me, make_signed_in, stub_provider, committed_sessions):
        stranger = make_signed_in()
        with committed_sessions() as db:
            self._request(db, me.user.id)
        with committed_sessions() as db:
            self._request(db, stranger.user.id)

        assert len(all_jobs(committed_sessions)) == 2

    @pytest.mark.parametrize("status", ["completed", "failed"])
    def test_a_finished_range_does_not_block_the_next(self, me, stub_provider, committed_sessions, status):
        _stage_range(committed_sessions, me.user.id, status=status)
        with committed_sessions() as db:
            self._request(db, me.user.id)

        assert len(all_jobs(committed_sessions)) == 2

    def test_a_deferred_range_still_counts_as_open(self, me, stub_provider, committed_sessions):
        waiting = _stage_range(
            committed_sessions, me.user.id, status="deferred", retry_after=datetime.now(UTC) + timedelta(hours=1)
        )

        with committed_sessions() as db, pytest.raises(core_exceptions.JobAlreadyRunningError) as refused:
            self._request(db, me.user.id)

        assert refused.value.job_id == waiting

    def test_default_refreshes_are_not_affected_either_way(self, me, stub_provider, committed_sessions, storage):
        with committed_sessions() as db:
            stage_job(db, me.user.id, kind=_Kind.REFRESH, provider="stub")
            db.commit()
        with committed_sessions() as db:
            self._request(db, me.user.id)
        with committed_sessions() as db:
            ingestion_service.accept_refresh(me.user.id, storage, db)
        with committed_sessions() as db:
            ingestion_service.accept_refresh(me.user.id, storage, db)

        assert len(all_jobs(committed_sessions)) == 4

    def test_two_requests_that_passed_the_lookup_together_are_settled_by_the_index(
        self, me, stub_provider, committed_sessions, monkeypatch
    ):
        with committed_sessions() as db:
            first = self._request(db, me.user.id)
        lookups = iter([None, first.id])
        monkeypatch.setattr(ingestion_crud, "get_open_range_refresh_job_id", lambda *_args: next(lookups))

        with committed_sessions() as db, pytest.raises(core_exceptions.JobAlreadyRunningError) as refused:
            self._request(db, me.user.id, days_back=9)

        assert refused.value.job_id == first.id
        assert [job.id for job in all_jobs(committed_sessions)] == [first.id]
        assert len(queued_events(committed_sessions)) == 1

    def test_a_job_that_finished_between_the_refusal_and_its_lookup_is_a_conflict_without_an_id(
        self, me, stub_provider, committed_sessions, monkeypatch
    ):
        with committed_sessions() as db:
            self._request(db, me.user.id)
        lookups = iter([None, None])
        monkeypatch.setattr(ingestion_crud, "get_open_range_refresh_job_id", lambda *_args: next(lookups))

        with committed_sessions() as db, pytest.raises(core_exceptions.ConflictError) as refused:
            self._request(db, me.user.id, days_back=9)

        assert not isinstance(refused.value, core_exceptions.JobAlreadyRunningError)


_WINDOW_START = datetime(2026, 1, 1, tzinfo=UTC)
# A literal on purpose: it pins how many days one chunk of a refresh covers.
_CHUNK = timedelta(days=30)


def _stage_range(
    committed_sessions, user_id: uuid.UUID, days: int = 100, provider: str | None = "stub", **job: object
) -> uuid.UUID:
    """Stage a refresh of ``provider`` (``None``: every provider) over ``days`` days from ``_WINDOW_START``."""
    with committed_sessions() as db:
        staged = stage_job(
            db,
            user_id,
            kind=_Kind.REFRESH,
            provider=provider,
            window_start=_WINDOW_START,
            window_end=_WINDOW_START + timedelta(days=days),
            **job,
        )
        db.commit()
    return staged.id


def _make_due(committed_sessions, job_id: uuid.UUID) -> None:
    """Make a deferred refresh due, as when the provider's rate limit has cleared."""
    with committed_sessions() as db:
        db.execute(
            update(ingestion_models.ActivityIngestionJob)
            .where(ingestion_models.ActivityIngestionJob.id == job_id)
            .values(retry_after=func.now() - timedelta(minutes=1))
        )
        db.commit()


_WEEKS_OF_TWENTY_DAYS = [
    (_WINDOW_START, _WINDOW_START + timedelta(days=7)),
    (_WINDOW_START + timedelta(days=7), _WINDOW_START + timedelta(days=14)),
    (_WINDOW_START + timedelta(days=14), _WINDOW_START + timedelta(days=20)),
]


def _steal(sessions, job_id: uuid.UUID) -> None:
    """Claim a running job as a second worker, as if the first one's lease had expired."""
    with sessions() as db:
        assert ingestion_crud.mark_processing(job_id, db, lease=timedelta(minutes=-5)) is not None
        db.commit()


def _close(sessions, job_id: uuid.UUID) -> None:
    """Close a running job, as the stale-job sweep does."""
    with sessions() as db:
        db.execute(
            update(ingestion_models.ActivityIngestionJob)
            .where(ingestion_models.ActivityIngestionJob.id == job_id)
            .values(status="failed", completed_at=func.now())
        )
        db.commit()


class TestARefreshInChunks:
    def test_a_range_of_one_provider_is_walked_by_that_providers_window(
        self, me, providers, committed_sessions, storage
    ):
        weekly = StubProvider("weekly", window=core_sync_range.WindowLimit(7)).register()
        weekly.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id, days=20, provider="weekly")

        ingestion_service.run_refresh_job(job_id, storage)

        assert [(start, stop) for _user, start, stop in weekly.calls] == _WEEKS_OF_TWENTY_DAYS
        assert read_job(committed_sessions, job_id).status == "completed"

    def test_a_range_of_every_provider_is_walked_by_the_strictest_window(
        self, me, stub_provider, committed_sessions, storage
    ):
        weekly = StubProvider("weekly", window=core_sync_range.WindowLimit(7)).register()
        stub_provider.link(me.user.id)
        weekly.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id, days=20, provider=None)

        ingestion_service.run_refresh_job(job_id, storage)

        assert [(start, stop) for _user, start, stop in stub_provider.calls] == _WEEKS_OF_TWENTY_DAYS
        assert [(start, stop) for _user, start, stop in weekly.calls] == _WEEKS_OF_TWENTY_DAYS

    def test_a_long_window_is_fetched_in_contiguous_chunks_that_share_their_boundaries(
        self, me, stub_provider, committed_sessions, storage
    ):
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id)

        stopped_with_chunks_left = ingestion_service.run_refresh_job(job_id, storage)

        end = _WINDOW_START + timedelta(days=100)
        assert stopped_with_chunks_left is False
        assert [(start, stop) for _user, start, stop in stub_provider.calls] == [
            (_WINDOW_START, _WINDOW_START + _CHUNK),
            (_WINDOW_START + _CHUNK, _WINDOW_START + 2 * _CHUNK),
            (_WINDOW_START + 2 * _CHUNK, _WINDOW_START + 3 * _CHUNK),
            (_WINDOW_START + 3 * _CHUNK, end),
        ]
        assert read_job(committed_sessions, job_id).status == "completed"

    def test_a_checkpoint_after_each_chunk_records_where_the_next_one_starts(
        self, me, stub_provider, committed_sessions, storage
    ):
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id)
        seen: list[tuple[str | None, datetime]] = []

        def look() -> None:
            row = read_job(committed_sessions, job_id)
            seen.append((row.cursor, row.updated_at))

        stub_provider.on_fetch = look

        ingestion_service.run_refresh_job(job_id, storage)

        assert [cursor for cursor, _ in seen] == [
            None,
            *[(_WINDOW_START + index * _CHUNK).isoformat() for index in (1, 2, 3)],
        ]
        assert [updated for _, updated in seen] == sorted(updated for _, updated in seen)
        assert len({updated for _, updated in seen}) == 4, "every checkpoint moves updated_at"

    def test_a_window_of_exactly_two_chunks_is_fetched_in_two_with_no_checkpoint_after_the_last(
        self, me, stub_provider, committed_sessions, storage
    ):
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id, days=60)

        assert ingestion_service.run_refresh_job(job_id, storage) is False

        assert [(start, stop) for _user, start, stop in stub_provider.calls] == [
            (_WINDOW_START, _WINDOW_START + _CHUNK),
            (_WINDOW_START + _CHUNK, _WINDOW_START + 2 * _CHUNK),
        ]
        row = read_job(committed_sessions, job_id)
        assert (row.status, row.cursor) == ("completed", (_WINDOW_START + _CHUNK).isoformat())

    def test_a_window_shorter_than_a_chunk_is_one_fetch_of_the_whole_window_and_writes_no_checkpoint(
        self, me, stub_provider, committed_sessions, storage
    ):
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id, days=10)

        ingestion_service.run_refresh_job(job_id, storage)

        assert [(start, stop) for _user, start, stop in stub_provider.calls] == [
            (_WINDOW_START, _WINDOW_START + timedelta(days=10))
        ]
        row = read_job(committed_sessions, job_id)
        assert (row.status, row.cursor) == ("completed", None)

    def test_a_checkpoint_inside_the_budget_keeps_the_job_claimed(
        self, me, stub_provider, committed_sessions, storage, monkeypatch
    ):
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id)
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 3600.0)
        statuses: list[str] = []
        stub_provider.on_fetch = lambda: statuses.append(read_job(committed_sessions, job_id).status)

        assert ingestion_service.run_refresh_job(job_id, storage) is False

        assert statuses == ["processing"] * 4
        assert read_job(committed_sessions, job_id).status == "completed"

    @pytest.mark.parametrize("take_over", [_steal, _close], ids=["taken-over", "closed"])
    def test_a_checkpoint_that_finds_the_claim_lost_stops_the_pass_without_writing(
        self, me, stub_provider, committed_sessions, storage, take_over
    ):
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id)
        stub_provider.on_fetch = lambda: take_over(committed_sessions, job_id)

        stopped_with_chunks_left = ingestion_service.run_refresh_job(job_id, storage)

        row = read_job(committed_sessions, job_id)
        assert stopped_with_chunks_left is False
        assert len(stub_provider.calls) == 1
        assert row.cursor is None
        assert row.status == ("processing" if take_over is _steal else "failed")
        assert row.activity_ids is None

    def test_a_pass_whose_budget_is_spent_releases_the_job_at_its_cursor_and_the_next_pass_resumes_there(
        self, me, stub_provider, committed_sessions, storage, monkeypatch
    ):
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id)
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 0.0)

        first = ingestion_service.run_refresh_job(job_id, storage)

        row = read_job(committed_sessions, job_id)
        assert (first, row.status, row.cursor) == (True, "pending", (_WINDOW_START + _CHUNK).isoformat())
        assert len(stub_provider.calls) == 1

        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 3600.0)
        second = ingestion_service.run_refresh_job(job_id, storage)

        assert second is False
        assert [start for _user, start, _stop in stub_provider.calls] == [
            _WINDOW_START + index * _CHUNK for index in (0, 1, 2, 3)
        ]
        assert read_job(committed_sessions, job_id).status == "completed"

    def test_the_last_chunk_completes_the_job_even_when_the_budget_is_spent(
        self, me, stub_provider, committed_sessions, storage, monkeypatch
    ):
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id, days=10)
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 0.0)

        assert ingestion_service.run_refresh_job(job_id, storage) is False

        assert read_job(committed_sessions, job_id).status == "completed"

    def test_an_in_process_range_hands_each_next_pass_to_the_back_of_the_pool(
        self, me, stub_provider, pool, committed_sessions, storage, monkeypatch
    ):
        stub_provider.link(me.user.id)
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 0.0)
        start = datetime.now(UTC).date() - timedelta(days=100)

        with committed_sessions() as db:
            job = ingestion_service.accept_refresh(
                me.user.id,
                storage,
                db,
                provider="stub",
                window_start=datetime.combine(start, datetime.min.time(), tzinfo=UTC),
                window_end=datetime.combine(start + timedelta(days=99), datetime.max.time(), tzinfo=UTC),
            )
        pool.drain()

        assert read_job(committed_sessions, job.id).status == "completed"
        assert len(stub_provider.calls) == 4
        assert len(pool.futures) == 4

    def test_an_in_process_range_hands_the_next_pass_to_the_redispatch_when_the_pool_is_full(
        self, me, stub_provider, committed_sessions, storage, monkeypatch
    ):
        no_room = _NoRoomForAContinuation()
        monkeypatch.setattr(ingestion_background, "_pool", no_room)
        stub_provider.link(me.user.id)
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 0.0)
        start = datetime.now(UTC).date() - timedelta(days=100)

        with committed_sessions() as db:
            job = ingestion_service.accept_refresh(
                me.user.id,
                storage,
                db,
                provider="stub",
                window_start=datetime.combine(start, datetime.min.time(), tzinfo=UTC),
                window_end=datetime.combine(start + timedelta(days=99), datetime.max.time(), tzinfo=UTC),
            )
        no_room.drain()
        no_room.shutdown(wait=True)

        row = read_job(committed_sessions, job.id)
        assert (row.status, row.retry_after, row.deferrals_without_progress) == ("deferred", None, 0)
        assert row.cursor is not None
        assert len(stub_provider.calls) == 1
        assert len(no_room.futures) == 1
        with committed_sessions() as db:
            read = ingestion_crud.get_ingestion_job(job.id, me.user.id, db)
        assert read is not None
        assert (read.status, read.retry_after) == ("queued", None)

    def test_the_redispatch_queues_a_handed_over_pass_again_and_the_range_completes(
        self, me, stub_provider, pool, committed_sessions, storage, hints
    ):
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id)
        with committed_sessions() as db:
            ingestion_crud.release_job(
                job_id, db, claim_token=ingestion_crud.mark_processing(job_id, db, lease=timedelta(seconds=300))
            )
            assert ingestion_crud.defer_released_job(job_id, db)
            db.commit()

        assert ingestion_service.redispatch_deferred_refreshes(storage) == 1
        pool.drain()

        assert read_job(committed_sessions, job_id).status == "completed"
        assert "JOB_STATUS_CHANGED" in [hint["message"] for _key, hint in hints]

    def test_a_full_pool_at_the_redispatch_keeps_the_job_for_the_next_run(
        self, me, stub_provider, committed_sessions, storage, monkeypatch
    ):
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id)
        with committed_sessions() as db:
            token = ingestion_crud.mark_processing(job_id, db, lease=timedelta(seconds=300))
            ingestion_crud.release_job(job_id, db, claim_token=token)
            assert ingestion_crud.defer_released_job(job_id, db)
            db.commit()
        monkeypatch.setattr(ingestion_constants, "SCHEDULED_SLOT_WAIT_SECONDS", 0.05)
        release = threading.Event()
        stuck = core_local_pool.BoundedPool("stuck", workers=1, max_pending=1)
        monkeypatch.setattr(ingestion_background, "_pool", stuck)
        stuck.submit(release.wait, 10)

        try:
            ingestion_service.redispatch_deferred_refreshes(storage)
        finally:
            release.set()
            stuck.shutdown(wait=True)

        row = read_job(committed_sessions, job_id)
        assert (row.status, row.retry_after, row.error_code, row.completed_at) == ("deferred", None, None, None)

    def test_a_rate_limit_mid_range_defers_the_job_at_the_unfinished_chunk_and_the_redispatch_resumes_there(
        self, me, stub_provider, pool, committed_sessions, storage
    ):
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id)
        limit = _rate_limited(datetime.now(UTC) + timedelta(hours=1))

        def limit_the_third_chunk() -> None:
            stub_provider.failure = limit if len(stub_provider.calls) == 3 else None

        stub_provider.on_fetch = limit_the_third_chunk

        assert ingestion_service.run_refresh_job(job_id, storage) is False

        row = read_job(committed_sessions, job_id)
        assert (row.status, row.cursor) == ("deferred", (_WINDOW_START + 2 * _CHUNK).isoformat())
        assert len(stub_provider.calls) == 3

        _make_due(committed_sessions, job_id)
        stub_provider.on_fetch = None
        stub_provider.failure = None
        assert ingestion_service.redispatch_deferred_refreshes(storage) == 1
        pool.drain()

        assert [start for _user, start, _stop in stub_provider.calls[3:]] == [
            _WINDOW_START + 2 * _CHUNK,
            _WINDOW_START + 3 * _CHUNK,
        ]
        assert read_job(committed_sessions, job_id).status == "completed"

    def test_a_failure_leaves_the_cursor_so_a_retry_resumes_from_it(
        self, me, stub_provider, committed_sessions, storage, durable_jobs
    ):
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id)
        stub_provider.on_fetch = lambda: setattr(
            stub_provider, "failure", RuntimeError("down") if len(stub_provider.calls) == 2 else None
        )

        with pytest.raises(core_exceptions.ProcessingError):
            ingestion_service.run_refresh_job(job_id, storage)

        row = read_job(committed_sessions, job_id)
        assert (row.status, row.cursor) == ("pending", (_WINDOW_START + _CHUNK).isoformat())
        stub_provider.on_fetch = None
        stub_provider.failure = None
        ingestion_service.run_refresh_job(job_id, storage)
        assert [start for _user, start, _stop in stub_provider.calls[2:]] == [
            _WINDOW_START + index * _CHUNK for index in (1, 2, 3)
        ]

    def test_a_default_window_is_one_chunk_and_lists_the_activities_it_stored(
        self, me, stub_provider, committed_sessions, storage
    ):
        stub_provider.link(me.user.id, activity_gpx())
        with committed_sessions() as db:
            job = stage_job(db, me.user.id, kind=_Kind.REFRESH)
            db.commit()

        ingestion_service.run_refresh_job(job.id, storage)

        (_user, start, end) = stub_provider.calls[0]
        assert len(stub_provider.calls) == 1
        assert end - start == timedelta(days=1)
        row = read_job(committed_sessions, job.id)
        assert row.status == "completed"
        assert [str(activity.id) for activity in activities_of(committed_sessions, me.user.id)] == row.activity_ids

    def test_a_range_sync_records_no_activity_ids(self, me, stub_provider, committed_sessions, storage):
        stub_provider.link(me.user.id, activity_gpx())
        job_id = _stage_range(committed_sessions, me.user.id, days=10)

        ingestion_service.run_refresh_job(job_id, storage)

        row = read_job(committed_sessions, job_id)
        assert len(activities_of(committed_sessions, me.user.id)) == 1
        assert (row.status, row.activity_ids) == ("completed", [])


class TestARefreshThatKeepsMeetingARateLimit:
    def test_it_is_failed_at_the_next_limit_once_it_was_deferred_the_most_times_without_progress(
        self, me, stub_provider, committed_sessions, storage, hints
    ):
        most = core_sync_runner.MAX_DEFERRALS_WITHOUT_PROGRESS
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id)
        with committed_sessions() as db:
            set_deferrals_without_progress(db, job_id, most)
            db.commit()
        stub_provider.failure = _rate_limited(datetime.now(UTC) + timedelta(hours=1))

        assert ingestion_service.run_refresh_job(job_id, storage) is False

        row = read_job(committed_sessions, job_id)
        assert (row.status, row.error_code, row.retry_after) == ("failed", "too_many_requests", None)
        assert row.completed_at is not None
        assert len(stub_provider.calls) == 1
        # A membership check: a failed named range also publishes ``activity.range_refresh_finished``, which can
        # push a notification hint.
        assert "JOB_STATUS_CHANGED" in [hint["message"] for _key, hint in hints]

    def test_one_deferral_short_of_the_most_is_still_deferred_and_counted(
        self, me, stub_provider, committed_sessions, storage
    ):
        most = core_sync_runner.MAX_DEFERRALS_WITHOUT_PROGRESS
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id)
        with committed_sessions() as db:
            set_deferrals_without_progress(db, job_id, most - 1)
            db.commit()
        stub_provider.failure = _rate_limited(datetime.now(UTC) + timedelta(hours=1))

        assert ingestion_service.run_refresh_job(job_id, storage) is False

        row = read_job(committed_sessions, job_id)
        assert (row.status, row.error_code, row.deferrals_without_progress) == ("deferred", None, most)

    def test_a_chunk_that_lands_restarts_the_count(self, me, stub_provider, committed_sessions, storage):
        most = core_sync_runner.MAX_DEFERRALS_WITHOUT_PROGRESS
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id)
        with committed_sessions() as db:
            set_deferrals_without_progress(db, job_id, most)
            db.commit()
        limit = _rate_limited(datetime.now(UTC) + timedelta(hours=1))
        stub_provider.on_fetch = lambda: setattr(
            stub_provider, "failure", limit if len(stub_provider.calls) == 2 else None
        )

        assert ingestion_service.run_refresh_job(job_id, storage) is False

        row = read_job(committed_sessions, job_id)
        assert (row.status, row.cursor, row.deferrals_without_progress) == (
            "deferred",
            (_WINDOW_START + _CHUNK).isoformat(),
            1,
        )

    def test_a_refresh_the_redispatch_keeps_bringing_back_into_the_limit_ends_failed(
        self, me, stub_provider, pool, committed_sessions, storage
    ):
        most = core_sync_runner.MAX_DEFERRALS_WITHOUT_PROGRESS
        stub_provider.link(me.user.id)
        job_id = _stage_range(committed_sessions, me.user.id)
        stub_provider.failure = _rate_limited(datetime.now(UTC) + timedelta(hours=1))
        ingestion_service.run_refresh_job(job_id, storage)

        for _ in range(most):
            _make_due(committed_sessions, job_id)
            assert ingestion_service.redispatch_deferred_refreshes(storage) == 1
            pool.drain()

        row = read_job(committed_sessions, job_id)
        assert (row.status, row.error_code) == ("failed", "too_many_requests")
        assert len(stub_provider.calls) == most + 1

    def test_the_code_is_the_one_core_gives_up_with(self):
        assert _ErrorCode.TOO_MANY_REQUESTS.value == core_sync_runner.RATE_LIMITED_ERROR_CODE


class TestTheSignOfLifeOfARefresh:
    @pytest.fixture
    def seen(self, providers) -> list[object]:
        """A provider that touches the job from inside its window, recording what it observed."""
        return []

    def _register(self, name: str, fetch) -> None:
        ingestion_provider_registry.register(
            ingestion_provider_registry.ActivityProvider(
                name, fetch, lambda *_args, **_kwargs: iter(()), core_sync_range.WindowLimit(None)
            )
        )

    def _stage(self, committed_sessions, user_id: uuid.UUID, **job: object) -> uuid.UUID:
        with committed_sessions() as db:
            staged = stage_job(db, user_id, kind=_Kind.REFRESH, provider="touching", **job)
            db.commit()
        return staged.id

    def test_the_callback_moves_updated_at_while_the_chunk_runs(self, me, committed_sessions, storage, seen):
        job_id = self._stage(committed_sessions, me.user.id)

        def fetch(user_id, start, end, touch):
            with committed_sessions() as db:
                db.execute(
                    update(ingestion_models.ActivityIngestionJob)
                    .where(ingestion_models.ActivityIngestionJob.id == job_id)
                    .values(updated_at=datetime.now(UTC) - timedelta(hours=1))
                )
                db.commit()
            before = read_job(committed_sessions, job_id).updated_at
            touch()
            seen.append((before, read_job(committed_sessions, job_id).updated_at))
            return []

        self._register("touching", fetch)

        ingestion_service.run_refresh_job(job_id, storage)

        ((before, after),) = seen
        assert after - before > timedelta(minutes=59)

    def test_a_lost_claim_found_by_the_callback_ends_the_pass_without_writing_or_blaming_the_provider(
        self, me, committed_sessions, storage, seen, app_log
    ):
        job_id = self._stage(committed_sessions, me.user.id)

        def fetch(user_id, start, end, touch):
            seen.append("asked")
            _steal(committed_sessions, job_id)
            touch()
            seen.append("went on")
            return []

        self._register("touching", fetch)

        assert ingestion_service.run_refresh_job(job_id, storage) is False

        row = read_job(committed_sessions, job_id)
        assert seen == ["asked"]
        assert (row.status, row.cursor, row.completed_at, row.error_code) == ("processing", None, None, None)
        assert [r for r in app_log.records if r.getMessage().startswith("Provider refresh failed")] == []

    def test_a_database_error_while_touching_is_a_warning_and_does_not_stop_the_window(
        self, me, committed_sessions, storage, seen, app_log, monkeypatch
    ):
        job_id = self._stage(committed_sessions, me.user.id)
        broken = test_database.lost_connection_error()

        def fail(*_args, **_kwargs):
            raise broken

        monkeypatch.setattr(ingestion_crud, "touch_claimed_job", fail)

        def fetch(user_id, start, end, touch):
            touch()
            seen.append("went on")
            return []

        self._register("touching", fetch)

        ingestion_service.run_refresh_job(job_id, storage)

        assert seen == ["went on"]
        assert read_job(committed_sessions, job_id).status == "completed"
        [warning] = [
            record
            for record in app_log.records
            if record.levelno == logging.WARNING and record.getMessage().startswith("Could not touch")
        ]
        assert warning.job_id == job_id


class TestTheScheduledFanOut:
    @pytest.fixture
    def users(self, committed_sessions):
        with committed_sessions() as db:
            created = [make_user(db, timezone="UTC") for _ in range(3)]
            db.commit()
        return sorted(created, key=lambda user: user.id)

    def _fan_out(self, storage) -> int:
        return ingestion_service.enqueue_scheduled_refreshes(storage)

    def test_queues_one_job_per_linked_user_and_runs_each(
        self, users, stub_provider, pool, storage, committed_sessions
    ):
        for user in users:
            stub_provider.link(user.id, activity_gpx(name=f"Ride of {user.username}"))

        queued = self._fan_out(storage)
        pool.drain()

        assert queued == 3
        jobs = all_jobs(committed_sessions)
        assert sorted(job.user_id for job in jobs) == [user.id for user in users]
        assert {job.status for job in jobs} == {"completed"}
        assert all(len(activities_of(committed_sessions, user.id)) == 1 for user in users)

    def test_a_user_linked_to_two_providers_gets_one_job(self, users, stub_provider, pool, storage, committed_sessions):
        second = StubProvider("second").register()
        stub_provider.link(users[0].id)
        stub_provider.link(users[1].id)
        second.link(users[1].id)
        second.link(users[2].id)

        queued = self._fan_out(storage)
        pool.drain()

        assert queued == 3
        assert len(all_jobs(committed_sessions)) == 3

    def test_a_user_whose_previous_refresh_has_not_finished_is_skipped(
        self, users, stub_provider, pool, storage, committed_sessions
    ):
        for user in users:
            stub_provider.link(user.id)
        with committed_sessions() as db:
            stage_job(db, users[0].id, kind=_Kind.REFRESH, status="processing")
            stage_job(db, users[1].id, kind=_Kind.REFRESH, status="deferred", retry_after=datetime.now(UTC))
            db.commit()

        queued = self._fan_out(storage)
        pool.drain()

        assert queued == 1
        assert [call[0] for call in stub_provider.calls] == [users[2].id]

    def test_a_user_with_an_open_range_sync_still_gets_the_scheduled_refresh(
        self, users, stub_provider, pool, storage, committed_sessions
    ):
        stub_provider.link(users[0].id)
        with committed_sessions() as db:
            stage_job(
                db,
                users[0].id,
                kind=_Kind.REFRESH,
                provider="stub",
                status="processing",
                window_start=_WINDOW_START,
                window_end=_WINDOW_START + _CHUNK,
            )
            db.commit()

        queued = self._fan_out(storage)
        pool.drain()

        assert queued == 1
        assert [call[0] for call in stub_provider.calls] == [users[0].id]
        assert sorted(job.window_start is None for job in all_jobs(committed_sessions)) == [False, True]

    def test_a_user_with_an_open_default_refresh_is_skipped_even_while_a_range_sync_is_open(
        self, users, stub_provider, pool, storage, committed_sessions
    ):
        stub_provider.link(users[0].id)
        with committed_sessions() as db:
            stage_job(db, users[0].id, kind=_Kind.REFRESH, status="processing")
            stage_job(
                db,
                users[0].id,
                kind=_Kind.REFRESH,
                provider="stub",
                status="processing",
                window_start=_WINDOW_START,
                window_end=_WINDOW_START + _CHUNK,
            )
            db.commit()

        assert self._fan_out(storage) == 0

    def test_a_fan_out_where_every_linked_user_is_still_busy_queues_nothing(
        self, users, stub_provider, pool, storage, committed_sessions
    ):
        stub_provider.link(users[0].id)
        with committed_sessions() as db:
            stage_job(db, users[0].id, kind=_Kind.REFRESH, status="processing")
            db.commit()

        assert self._fan_out(storage) == 0
        assert stub_provider.calls == []

    def test_pages_through_every_linked_user(self, stub_provider, pool, storage, committed_sessions, monkeypatch):
        monkeypatch.setattr(ingestion_service, "_REFRESH_FANOUT_BATCH_SIZE", 2)
        with committed_sessions() as db:
            created = [make_user(db, timezone="UTC") for _ in range(5)]
            db.commit()
        for user in created:
            stub_provider.link(user.id)

        queued = self._fan_out(storage)
        pool.drain()

        assert queued == 5
        assert {job.user_id for job in all_jobs(committed_sessions)} == {user.id for user in created}

    def test_a_full_pool_is_waited_on_so_every_linked_user_is_refreshed(
        self, stub_provider, committed_sessions, storage, monkeypatch
    ):
        busy = DrainedPool("test-ingestion", workers=1, max_pending=3)
        monkeypatch.setattr(ingestion_background, "_pool", busy)
        with committed_sessions() as db:
            created = [make_user(db, timezone="UTC") for _ in range(7)]
            db.commit()
        for user in created:
            stub_provider.link(user.id)

        try:
            queued = self._fan_out(storage)
            busy.drain()
        finally:
            busy.shutdown(wait=True)

        assert queued == 7
        assert {job.status for job in all_jobs(committed_sessions)} == {"completed"}

    def test_a_job_whose_slot_never_comes_is_failed_so_the_user_is_not_blocked(
        self, users, stub_provider, committed_sessions, storage, monkeypatch
    ):
        release = threading.Event()
        stuck = core_local_pool.BoundedPool("stuck", workers=1, max_pending=1)
        monkeypatch.setattr(ingestion_background, "_pool", stuck)
        monkeypatch.setattr(ingestion_constants, "SCHEDULED_SLOT_WAIT_SECONDS", 0.05)
        stuck.submit(release.wait, 10)
        stub_provider.link(users[0].id)

        try:
            self._fan_out(storage)
        finally:
            release.set()
            stuck.shutdown(wait=True)

        (job,) = all_jobs(committed_sessions)
        assert (job.status, job.error_code) == ("failed", _ErrorCode.PROCESSING_FAILED.value)

    def test_nothing_is_queued_when_no_provider_has_a_linked_user(self, providers, pool, storage, committed_sessions):
        assert self._fan_out(storage) == 0
        assert all_jobs(committed_sessions) == []


class TestDeferredRefreshes:
    def test_one_whose_wait_is_over_is_queued_again_and_runs(
        self, me, stub_provider, pool, storage, committed_sessions
    ):
        stub_provider.link(me.user.id, activity_gpx())
        with committed_sessions() as db:
            due = stage_job(
                db,
                me.user.id,
                kind=_Kind.REFRESH,
                status="deferred",
                retry_after=datetime.now(UTC) - timedelta(minutes=1),
            )
            db.commit()

        released = ingestion_service.redispatch_deferred_refreshes(storage)
        pool.drain()

        assert released == 1
        row = read_job(committed_sessions, due.id)
        assert (row.status, row.retry_after) == ("completed", None)
        assert len(activities_of(committed_sessions, me.user.id)) == 1

    def test_a_backlog_larger_than_one_batch_is_queued_a_batch_at_a_time(
        self, me, stub_provider, pool, storage, committed_sessions, monkeypatch
    ):
        monkeypatch.setattr(ingestion_service, "_DEFERRED_REDISPATCH_BATCH_SIZE", 2)
        with committed_sessions() as db:
            users = [make_user(db, timezone="UTC") for _ in range(3)]
            for user in users:
                stage_job(
                    db,
                    user.id,
                    kind=_Kind.REFRESH,
                    status="deferred",
                    retry_after=datetime.now(UTC) - timedelta(minutes=1),
                )
            db.commit()

        released = ingestion_service.redispatch_deferred_refreshes(storage)
        pool.drain()

        assert released == 3
        assert {job.status for job in all_jobs(committed_sessions)} == {"completed"}

    def test_each_one_queued_again_is_told_to_its_owner_once(
        self, me, stub_provider, storage, committed_sessions, hints, monkeypatch
    ):
        monkeypatch.setattr(ingestion_service, "run_in_background_or_fail", lambda *_args, **_kwargs: None)
        with committed_sessions() as db:
            due = stage_job(
                db,
                me.user.id,
                kind=_Kind.REFRESH,
                status="deferred",
                retry_after=datetime.now(UTC) - timedelta(minutes=1),
            )
            db.commit()

        ingestion_service.redispatch_deferred_refreshes(storage)

        assert [(hint["message"], hint["job_id"]) for _key, hint in hints] == [("JOB_STATUS_CHANGED", str(due.id))]

    def test_one_still_waiting_is_left_alone(self, me, stub_provider, pool, storage, committed_sessions):
        with committed_sessions() as db:
            waiting = stage_job(
                db,
                me.user.id,
                kind=_Kind.REFRESH,
                status="deferred",
                retry_after=datetime.now(UTC) + timedelta(hours=1),
            )
            db.commit()

        assert ingestion_service.redispatch_deferred_refreshes(storage) == 0
        assert read_job(committed_sessions, waiting.id).status == "deferred"
        assert stub_provider.calls == []

    def test_a_duplicate_run_of_a_waiting_job_does_not_claim_it(self, me, stub_provider, committed_sessions, storage):
        with committed_sessions() as db:
            waiting = stage_job(
                db,
                me.user.id,
                kind=_Kind.REFRESH,
                status="deferred",
                retry_after=datetime.now(UTC) + timedelta(hours=1),
            )
            db.commit()

        ingestion_service.run_refresh_job(waiting.id, storage)

        assert read_job(committed_sessions, waiting.id).status == "deferred"
        assert stub_provider.calls == []

    def test_the_stale_job_sweep_does_not_fail_a_job_that_waits_on_purpose(
        self, me, platform, storage, committed_sessions
    ):
        with committed_sessions() as db:
            waiting = stage_job(
                db,
                me.user.id,
                kind=_Kind.REFRESH,
                status="deferred",
                updated_at=datetime.now(UTC) - timedelta(days=3),
                retry_after=datetime.now(UTC) + timedelta(hours=1),
            )
            db.commit()

        ingestion_service.fail_stale_ingestion_jobs(platform.clock, storage)

        assert read_job(committed_sessions, waiting.id).status == "deferred"


class TestRefreshesLostWithThePool:
    @pytest.fixture(autouse=True)
    def _single_process(self, monkeypatch):
        monkeypatch.setattr(core_config.settings, "WEB_WORKERS", 1)

    @pytest.mark.parametrize("status", ["pending", "processing"])
    def test_a_restart_fails_the_refresh_the_lost_pool_held_so_the_next_run_queues_again(
        self, me, status, committed_sessions
    ):
        with committed_sessions() as db:
            lost = stage_job(db, me.user.id, kind=_Kind.REFRESH, status=status)
            db.commit()

        assert ingestion_service.fail_orphaned_local_refreshes() == 1

        row = read_job(committed_sessions, lost.id)
        assert (row.status, row.error_code) == ("failed", _ErrorCode.PROCESSING_FAILED.value)
        with committed_sessions() as db:
            assert (
                ingestion_service.activity_ingestion_crud.get_user_ids_with_open_default_refresh([me.user.id], db)
                == set()
            )

    @pytest.mark.parametrize("status", ["pending", "processing"])
    def test_a_restart_leaves_a_range_sync_to_be_resumed(self, me, status, committed_sessions):
        range_job = _stage_range(committed_sessions, me.user.id, status=status)

        assert ingestion_service.fail_orphaned_local_refreshes() == 0

        assert read_job(committed_sessions, range_job).status == status

    def test_keeps_what_the_pool_does_not_own(self, me, committed_sessions):
        with committed_sessions() as db:
            deferred = stage_job(db, me.user.id, kind=_Kind.REFRESH, status="deferred", retry_after=datetime.now(UTC))
            upload = stage_job(db, me.user.id, staged_key="x.gpx")
            done = stage_job(db, me.user.id, kind=_Kind.REFRESH, status="completed")
            db.commit()

        assert ingestion_service.fail_orphaned_local_refreshes() == 0

        assert [read_job(committed_sessions, job.id).status for job in (deferred, upload, done)] == [
            "deferred",
            "pending",
            "completed",
        ]

    def test_a_durable_worker_keeps_its_leased_refresh(self, me, committed_sessions, monkeypatch):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
        with committed_sessions() as db:
            leased = stage_job(db, me.user.id, kind=_Kind.REFRESH, status="processing")
            db.commit()

        assert ingestion_service.fail_orphaned_local_refreshes() == 0
        assert read_job(committed_sessions, leased.id).status == "processing"

    def test_a_sibling_web_workers_refresh_is_left_alone(self, me, committed_sessions, monkeypatch):
        monkeypatch.setattr(core_config.settings, "WEB_WORKERS", 2)
        with committed_sessions() as db:
            sibling = stage_job(db, me.user.id, kind=_Kind.REFRESH, status="processing")
            db.commit()

        assert ingestion_service.fail_orphaned_local_refreshes() == 0
        assert read_job(committed_sessions, sibling.id).status == "processing"


class TestRegisteringAProvider:
    def test_registering_a_name_again_replaces_the_provider_instead_of_asking_it_twice(self, me, providers, pool):
        first = StubProvider().register()
        second = StubProvider().register()
        second.link(me.user.id)

        _refresh(me)
        pool.drain()

        assert (len(first.calls), len(second.calls)) == (0, 1)

    def test_every_registered_provider_is_asked_for_the_same_window(self, me, providers, pool):
        left, right = StubProvider("left").register(), StubProvider("right").register()
        left.link(me.user.id)
        right.link(me.user.id)

        _refresh(me)
        pool.drain()

        assert left.calls[0][1:] == right.calls[0][1:]


class TestARateLimitIsNotAFailure:
    def test_the_deferral_is_logged_at_info_and_nothing_at_warning_or_above(self, me, stub_provider, pool, app_log):
        stub_provider.link(me.user.id)
        stub_provider.failure = _rate_limited(datetime.now(UTC) + timedelta(hours=1))

        _refresh(me)
        pool.drain()

        assert [record for record in app_log.records if record.levelno >= logging.WARNING] == []
        assert any(
            (record.levelno, record.getMessage())
            == (logging.INFO, "Provider refresh deferred until the rate limit clears")
            for record in app_log.records
        )


class _NoRoomForAContinuation(DrainedPool):
    """A pool that takes a refresh but has no room for the next pass it queues."""

    def __init__(self) -> None:
        super().__init__("test-ingestion-no-room")

    def submit_if_running(self, run, /, *args, **kwargs):
        raise core_local_pool.PoolFullError("full")
