"""The end of a bulk import repairs the derived work it may have lost, through each module's own net."""

import uuid
from unittest.mock import MagicMock

import jasil.runtime as platform_runtime
import pytest
from jasil.events import new_event
from jasil.jobs.registry import JobHandlerRegistry

import core.job_queues as core_job_queues
import core.scheduler as core_scheduler
import module_registry as runtime_module_registry
import modules.activities.activity_calories.scheduled_jobs as calories_jobs
import modules.activities.activity_geocoding.scheduled_jobs as geocoding_jobs
import modules.activities.activity_ingestion.events as ingestion_events
import modules.activities.activity_thumbnail.service as thumbnail_service
import modules.training.training_load.events as training_load_events
import modules.training.training_load.scheduled_jobs as training_load_jobs
import modules.training.training_threshold_detection.scheduled_jobs as detection_jobs

_CATCH_UPS = {
    "training_load.catch_up_bulk_import",
    "activity_calories.catch_up_bulk_import",
    "activity_geocoding.catch_up_bulk_import",
    "activity_thumbnail.catch_up_bulk_import",
}
_NOTIFICATION = "activity_ingestion.notify_bulk_import_finished"
_AFTER_EFFORTS = "training_threshold_detection.catch_up_efforts"


def _finished(*, files_imported: int = 1):
    payload = ingestion_events.BulkImportFinishedPayload(
        user_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        import_source="generic",
        outcome="succeeded",
        files_imported=files_imported,
        files_skipped=1,
        files_failed=0,
    )
    return new_event(ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED, payload.model_dump(mode="json"), source="test")


def _efforts_caught_up():
    return new_event(training_load_events.TRAINING_LOAD_EFFORTS_CAUGHT_UP, {}, source="test")


def _durable() -> JobHandlerRegistry:
    registry = JobHandlerRegistry()
    runtime_module_registry.register_durable_handlers(registry)
    return registry


class _Recorder:
    def __init__(self) -> None:
        self.handlers: dict[str, list] = {}

    def subscribe(self, event_type, handler) -> None:
        self.handlers.setdefault(event_type, []).append(handler)


def _bus(field: str) -> _Recorder:
    recorder = _Recorder()
    for module in runtime_module_registry.MODULES:
        register = getattr(module, field)
        if register is not None:
            register(recorder)
    return recorder


@pytest.fixture
def ran(monkeypatch) -> list[str]:
    """Every net replaced by a record of its run."""
    calls: list[str] = []
    for owner, name in (
        (training_load_jobs, "run_effort_sweep"),
        (training_load_jobs, "run_load_sweep"),
        (calories_jobs, "run_calorie_sweep"),
        (detection_jobs, "run_detection_sweep"),
        (geocoding_jobs, "run_missing_location_backfill"),
        (thumbnail_service, "generate_missing_activity_thumbnails"),
    ):
        monkeypatch.setattr(owner, name, lambda *_args, name=name, **_kwargs: calls.append(name))
    return calls


@pytest.fixture
def queued():
    """The one-shot jobs on the scheduler, run on demand and removed after the test."""

    def run() -> list[str]:
        jobs = core_scheduler.scheduler.get_jobs()
        for job in jobs:
            job.remove()
            job.func(*job.args)
        return [job.id for job in jobs]

    core_scheduler.scheduler.remove_all_jobs()
    yield run
    core_scheduler.scheduler.remove_all_jobs()


class TestRegistration:
    def test_every_catch_up_is_a_durable_handler_on_the_enrichment_queue_with_its_module_net(self):
        registry = _durable()
        nets = {net.subscriber_id: net for module in runtime_module_registry.MODULES for net in module.nets}

        assert set(registry.subscribers_for(ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED)) == _CATCH_UPS | {
            _NOTIFICATION
        }
        assert registry.subscribers_for(training_load_events.TRAINING_LOAD_EFFORTS_CAUGHT_UP) == (_AFTER_EFFORTS,)
        for subscriber_id in _CATCH_UPS | {_AFTER_EFFORTS}:
            assert registry.queue_for(subscriber_id) == core_job_queues.ENRICHMENT
            assert nets[subscriber_id].backfill is not None

    def test_the_network_bound_catch_ups_are_on_the_network_pool_and_the_others_are_not(self):
        quick, network = _bus("register_bus"), _bus("register_bus_enrichment")
        event = ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED

        assert (len(quick.handlers[event]), len(network.handlers[event])) == (3, 2)
        assert len(quick.handlers[training_load_events.TRAINING_LOAD_EFFORTS_CAUGHT_UP]) == 1

    def test_what_runs_on_the_network_pool_is_what_the_durable_profile_puts_on_the_enrichment_queue(self):
        """One classification for both profiles; the database catch-ups only queue a job, and migrations have no bus."""
        registry = _durable()
        network = _bus("register_bus_enrichment")

        on_the_network_pool = {
            subscriber_id
            for event_type in network.handlers
            for subscriber_id in registry.subscribers_for(event_type)
            if registry.queue_for(subscriber_id) == core_job_queues.ENRICHMENT
        }
        enrichment = {
            subscriber_id
            for subscriber_id in registry.subscriber_ids()
            if registry.queue_for(subscriber_id) == core_job_queues.ENRICHMENT
            and not subscriber_id.startswith("migrations.")
        }
        assert all(set(registry.subscribers_for(event_type)) & on_the_network_pool for event_type in network.handlers)
        assert enrichment - on_the_network_pool == {_AFTER_EFFORTS}


class TestOnTheBus:
    def test_the_end_of_an_import_runs_each_net_once_and_detection_after_the_efforts(self, ran, queued):
        events = platform_runtime.get_active_platform().events
        for module in runtime_module_registry.MODULES:
            for register in (module.register_bus, module.register_bus_enrichment):
                if register is not None:
                    register(events)

        events.publish(_finished())

        assert sorted(ran) == ["generate_missing_activity_thumbnails", "run_missing_location_backfill"]
        ran.clear()
        assert len(queued()) == 2
        assert sorted(ran) == ["run_calorie_sweep", "run_effort_sweep", "run_load_sweep"]
        assert ran.index("run_effort_sweep") < ran.index("run_load_sweep")
        ran.clear()
        assert len(queued()) == 1
        assert ran == ["run_detection_sweep"]

    def test_every_import_queues_its_passes_under_the_same_ids_so_waiting_ones_are_shared(self, ran, queued):
        events = MagicMock()
        for module in runtime_module_registry.MODULES:
            if module.register_bus is not None:
                module.register_bus(events)
        handlers = [
            call.args[1]
            for call in events.subscribe.call_args_list
            if call.args[0] == ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED
        ]

        for _ in range(2):
            for handler in handlers:
                handler(_finished())

        # A running scheduler replaces a waiting job of the same id; this one is not running and lists them all.
        assert sorted(set(queued())) == ["endurain_calorie_sweep_oneshot", "endurain_training_load_catch_up_oneshot"]

    def test_an_import_that_added_nothing_runs_no_net(self, ran, queued):
        events = platform_runtime.get_active_platform().events
        for module in runtime_module_registry.MODULES:
            for register in (module.register_bus, module.register_bus_enrichment):
                if register is not None:
                    register(events)

        events.publish(_finished(files_imported=0))

        assert queued() == []
        assert ran == []


class TestOnTheDurablePath:
    @pytest.mark.parametrize(
        ("subscriber_id", "expected"),
        [
            ("training_load.catch_up_bulk_import", ["run_effort_sweep", "run_load_sweep"]),
            ("activity_calories.catch_up_bulk_import", ["run_calorie_sweep"]),
            ("activity_geocoding.catch_up_bulk_import", ["run_missing_location_backfill"]),
            ("activity_thumbnail.catch_up_bulk_import", ["generate_missing_activity_thumbnails"]),
        ],
    )
    def test_the_handler_runs_the_net_inline(self, ran, subscriber_id, expected):
        _durable().get(subscriber_id)(_finished())

        assert ran == expected

    @pytest.mark.parametrize("subscriber_id", sorted(_CATCH_UPS))
    def test_an_import_that_added_nothing_runs_no_net(self, ran, subscriber_id):
        _durable().get(subscriber_id)(_finished(files_imported=0))

        assert ran == []

    def test_detection_runs_once_the_efforts_are_caught_up(self, ran):
        _durable().get(_AFTER_EFFORTS)(_efforts_caught_up())

        assert ran == ["run_detection_sweep"]

    @pytest.mark.parametrize(
        ("subscriber_id", "lock_name", "left"),
        [
            ("training_load.catch_up_bulk_import", training_load_jobs.SWEEP_LOCK_NAME, ["run_load_sweep"]),
            ("activity_calories.catch_up_bulk_import", calories_jobs.SWEEP_LOCK_NAME, []),
            ("activity_geocoding.catch_up_bulk_import", geocoding_jobs.BACKFILL_LOCK_NAME, []),
        ],
    )
    def test_it_does_not_run_beside_the_scheduled_pass(self, ran, subscriber_id, lock_name, left):
        """The single-process lock always acquires, so the scheduler itself has to keep the two apart."""
        handler = _durable().get(subscriber_id)

        core_scheduler.run_locked_job(lock_name, handler, _finished())

        assert ran == left

    def test_the_thumbnail_catch_up_does_not_run_beside_a_backfill_pass(self, ran):
        handler = _durable().get("activity_thumbnail.catch_up_bulk_import")

        with core_scheduler.sole_run(thumbnail_service.BACKFILL_LOCK_NAME) as alone:
            assert alone
            handler(_finished())

        assert ran == []
        handler(_finished())
        assert ran == ["generate_missing_activity_thumbnails"]
