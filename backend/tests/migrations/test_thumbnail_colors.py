"""The thumbnail colours data migration: the walk that draws the stored thumbnails again in their sports' colours."""

import dataclasses
import uuid

import jasil.jobs.registry as jobs_registry
import jasil.runtime as platform_runtime
import pytest
import sqlalchemy as sa
from jasil.events import new_event
from sqlalchemy.orm import Session

import core.config as core_config
import core.exceptions as core_exceptions
import core.job_queues as core_job_queues
import core.local_pool as core_local_pool
import migrations.events as migrations_events
import migrations.models as migrations_models
import migrations.thumbnail_colors as colors_job
import migrations.walk as migrations_walk
import module_registry
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_thumbnail.constants as thumbnail_constants
import modules.activities.activity_thumbnail.migration_service as thumbnail_migration
import modules.activities.activity_thumbnail.render as thumbnail_render
from tests._factories.activities import make_activity, make_samples
from tests._factories.users import make_user
from tests._helpers.pools import DrainedPool

_AREA = thumbnail_constants.THUMBNAIL_STORAGE_AREA
_STALE = b"one colour"
_RECOLOURED = b"sport colours"


@pytest.fixture
def storage():
    return platform_runtime.get_active_platform().storage


@pytest.fixture
def isolation():
    return platform_runtime.get_active_platform().isolation


@pytest.fixture
def state():
    return platform_runtime.get_active_platform().state


@pytest.fixture(autouse=True)
def renders(monkeypatch):
    """Stand in for the renderer, which would fetch map tiles: every render draws the same bytes."""
    monkeypatch.setattr(thumbnail_render, "render_activity_thumbnail", lambda _activity_id, _lines, **_: _RECOLOURED)


def _thumbnailed(db: Session, storage, *, route: bool = True) -> uuid.UUID:
    activity = make_activity(db, make_user(db).id)
    if route:
        make_samples(db, activity, [0, 1000], latitude=[45.0, 45.01], longitude=[6.0, 6.01])
    activity_integration.set_thumbnail_key(activity.id, f"{activity.id}.webp", db)
    storage.save(_AREA, f"{activity.id}.webp", _STALE, "image/webp")
    return activity.id


def _stored_in_one_colour(db: Session, storage) -> list[uuid.UUID]:
    """Store two activities whose thumbnails are drawn in one colour, and one without a thumbnail.

    The migration is set pending, as its revision registers it on such a database.

    Returns:
        The ids of the activities with a thumbnail, in id order.
    """
    activity_ids = sorted(_thumbnailed(db, storage) for _ in range(2))
    make_activity(db, make_user(db).id)
    db.get(migrations_models.Migration, colors_job.MIGRATION_ID).executed = False
    db.commit()
    return activity_ids


def _blob(storage, activity_id: uuid.UUID) -> bytes | None:
    return storage.get(_AREA, f"{activity_id}.webp")


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, colors_job.MIGRATION_ID).executed


class TestRunningABatch:
    def test_draws_every_stored_thumbnail_again_in_place_and_marks_the_migration_executed(
        self, db, storage, isolation, state
    ):
        activity_ids = _stored_in_one_colour(db, storage)

        assert colors_job.run_batch(storage, isolation, state, None) is False

        assert [_blob(storage, activity_id) for activity_id in activity_ids] == [_RECOLOURED, _RECOLOURED]
        assert [activity_integration.get_thumbnail_key(activity_id, db) for activity_id in activity_ids] == [
            f"{activity_id}.webp" for activity_id in activity_ids
        ]
        assert _executed(db)

    def test_walks_more_than_one_listed_batch(self, db, storage, isolation, state, monkeypatch):
        monkeypatch.setattr(colors_job, "_BATCH_SIZE", 1)
        activity_ids = _stored_in_one_colour(db, storage)

        assert colors_job.run_batch(storage, isolation, state, None) is False

        assert [_blob(storage, activity_id) for activity_id in activity_ids] == [_RECOLOURED, _RECOLOURED]

    def test_a_pass_that_spends_its_budget_draws_one_thumbnail_and_the_next_resumes_after_it(
        self, db, storage, isolation, state
    ):
        first, second = _stored_in_one_colour(db, storage)

        assert colors_job.run_batch(storage, isolation, state, 0) is True
        assert (_blob(storage, first), _blob(storage, second)) == (_RECOLOURED, _STALE)
        assert colors_job.run_batch(storage, isolation, state, 0) is True
        assert _blob(storage, second) == _RECOLOURED
        assert not _executed(db)

        assert colors_job.run_batch(storage, isolation, state, 0) is False
        assert _executed(db)

    def test_a_thumbnail_whose_route_is_gone_is_kept_and_counted_as_skipped(
        self, db, storage, isolation, state, caplog
    ):
        activity_ids = _stored_in_one_colour(db, storage)
        routeless = _thumbnailed(db, storage, route=False)
        db.commit()

        with caplog.at_level("INFO"):
            assert colors_job.run_batch(storage, isolation, state, None) is False

        assert _blob(storage, routeless) == _STALE
        assert activity_integration.get_thumbnail_key(routeless, db) == f"{routeless}.webp"
        [finished] = [r for r in caplog.records if r.getMessage() == "Thumbnail recolouring finished"]
        assert (finished.rendered, finished.skipped, finished.failed) == (len(activity_ids), 1, 0)

    def test_a_thumbnail_that_fails_is_logged_counted_and_kept_and_the_walk_goes_on(
        self, db, storage, isolation, state, monkeypatch, caplog
    ):
        failing, other = _stored_in_one_colour(db, storage)
        real = thumbnail_migration.rerender_thumbnail

        def flaky(activity_id, storage):
            if activity_id == failing:
                raise ValueError("unexpected")
            return real(activity_id, storage)

        monkeypatch.setattr(thumbnail_migration, "rerender_thumbnail", flaky)

        with caplog.at_level("INFO"):
            assert colors_job.run_batch(storage, isolation, state, None) is False

        assert (_blob(storage, failing), _blob(storage, other)) == (_STALE, _RECOLOURED)
        assert _executed(db)
        [finished] = [r for r in caplog.records if r.getMessage() == "Thumbnail recolouring finished"]
        assert (finished.rendered, finished.failed) == (1, 1)

    def test_a_tile_server_out_of_reach_stops_the_pass_and_a_later_pass_draws_the_thumbnail(
        self, db, storage, isolation, state, monkeypatch
    ):
        first, second = _stored_in_one_colour(db, storage)

        def unavailable(_activity_id, _lines, **_):
            raise core_exceptions.ServiceUnavailableError("The map tile server did not serve every tile")

        monkeypatch.setattr(thumbnail_render, "render_activity_thumbnail", unavailable)
        with pytest.raises(core_exceptions.ServiceUnavailableError):
            colors_job.run_batch(storage, isolation, state, None)
        assert (_blob(storage, first), _blob(storage, second)) == (_STALE, _STALE)
        assert not _executed(db)

        monkeypatch.setattr(
            thumbnail_render, "render_activity_thumbnail", lambda _activity_id, _lines, **_: _RECOLOURED
        )
        assert colors_job.run_batch(storage, isolation, state, None) is False

        assert (_blob(storage, first), _blob(storage, second)) == (_RECOLOURED, _RECOLOURED)
        assert _executed(db)

    def test_the_operator_sees_the_walk_start_progress_and_finish_on_the_console(
        self, db, storage, isolation, state, caplog
    ):
        activity_ids = _stored_in_one_colour(db, storage)

        with caplog.at_level("INFO"):
            results = [colors_job.run_batch(storage, isolation, state, 0) for _ in range(len(activity_ids) + 1)]

        assert results[-1] is False
        walk = [r for r in caplog.records if r.getMessage().startswith("Thumbnail recolouring")]
        [started] = [r for r in walk if r.getMessage() == "Thumbnail recolouring started"]
        progress = [r for r in walk if r.getMessage() == "Thumbnail recolouring in progress"]
        [finished] = [r for r in walk if r.getMessage() == "Thumbnail recolouring finished"]
        assert started.thumbnails == len(activity_ids)
        # A zero budget draws one thumbnail a pass; the pass after the last one finds none left and finishes.
        assert [r.left for r in progress] == [1, 0], "one line per pass, with what is left"
        assert [r.rendered for r in progress] == [1, 2], "the walk's totals so far"
        assert (finished.rendered, finished.skipped, finished.failed) == (len(activity_ids), 0, 0)
        assert all(r.levelname == "INFO" and r.console is True for r in (started, *progress, finished))
        assert list(state.iter_keys(migrations_walk.state_key(colors_job.WALK, ""))) == [], (
            "the position and totals are cleared once reported"
        )


@pytest.fixture
def pool(monkeypatch):
    recorded = DrainedPool("test-thumbnail-colors", workers=1, max_pending=2)
    monkeypatch.setattr(colors_job, "WALK", dataclasses.replace(colors_job.WALK, pool=recorded))
    yield recorded
    recorded.shutdown(wait=True)


def _requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t ORDER BY created_at"),
            {"t": migrations_events.THUMBNAIL_COLORS_REQUESTED},
        )
    )


class TestRequestingTheWalk:
    def test_without_durable_jobs_a_request_draws_the_thumbnails_on_the_pool(
        self, committed_sessions, storage, pool, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            activity_ids = _stored_in_one_colour(db, storage)

        colors_job.request_thumbnail_colors()
        pool.drain()

        with committed_sessions() as db:
            assert [_blob(storage, activity_id) for activity_id in activity_ids] == [_RECOLOURED, _RECOLOURED]
            assert _executed(db)
            assert _requests(db) == []

    @pytest.mark.parametrize("durable", [True, False])
    def test_once_the_migration_is_executed_it_does_nothing(self, db, pool, monkeypatch, durable):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", durable)
        submitted: list[object] = []
        monkeypatch.setattr(pool, "submit", lambda *args, **kwargs: submitted.append(args))

        colors_job.request_thumbnail_colors()

        assert submitted == []
        assert _requests(db) == []

    def test_runs_at_startup_and_every_hour_under_a_lock_of_its_own(self):
        [job] = colors_job.recurring_jobs()

        assert (job.func, job.minutes) == (colors_job.request_thumbnail_colors, 60)
        assert job.lock_name not in (None, colors_job.LOCK_NAME)
        assert job in module_registry.recurring_jobs()
        tasks = {task.name: task for task in module_registry.startup_tasks()}
        assert (tasks["request_thumbnail_colors"].func, tasks["request_thumbnail_colors"].lock_name) == (
            colors_job.request_thumbnail_colors,
            None,
        )


def _event():
    return new_event(migrations_events.THUMBNAIL_COLORS_REQUESTED, {}, source="test")


def _module() -> module_registry.RuntimeModule:
    [module] = [module for module in module_registry.MODULES if module.name == "migrations_thumbnail_colors"]
    return module


class TestTheDurableHandler:
    def test_the_job_of_a_request_draws_the_thumbnails(self, db, storage):
        activity_ids = _stored_in_one_colour(db, storage)

        colors_job.handle_thumbnail_colors_requested(_event())

        assert [_blob(storage, activity_id) for activity_id in activity_ids] == [_RECOLOURED, _RECOLOURED]
        assert _executed(db)

    def test_is_registered_on_the_enrichment_queue_with_an_exempt_net(self):
        registry = jobs_registry.JobHandlerRegistry()

        colors_job.register_durable_handlers(registry)

        assert registry.subscribers_for(migrations_events.THUMBNAIL_COLORS_REQUESTED) == (
            colors_job.COLORS_SUBSCRIBER_ID,
        )
        assert registry.queue_for(colors_job.COLORS_SUBSCRIBER_ID) == core_job_queues.ENRICHMENT
        [net] = colors_job.DURABLE_SUBSCRIBER_NETS
        assert (net.subscriber_id, net.backfill) == (colors_job.COLORS_SUBSCRIBER_ID, None)
        assert net.exempt_reason
        assert (_module().register_durable, _module().nets) == (
            colors_job.register_durable_handlers,
            colors_job.DURABLE_SUBSCRIBER_NETS,
        )


class TestShutdown:
    def test_stops_the_walks_pool(self, monkeypatch):
        pool = core_local_pool.BoundedPool("test-thumbnail-colors", workers=1, max_pending=2)
        monkeypatch.setattr(colors_job, "WALK", dataclasses.replace(colors_job.WALK, pool=pool))

        _module().shutdown()

        assert pool.submit_if_running(lambda: None) is None
