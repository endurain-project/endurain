"""The in-process subscriber pools: network-bound derived work cannot push out quick work."""

import threading
from unittest.mock import MagicMock

import pytest
from jasil.events import new_event

import core.local_pool as core_local_pool
import module_registry as runtime_module_registry
import modules.activities.activity.events as activity_events
import modules.activities.activity_ingestion.events as ingestion_events


class _Bus:
    """An event bus that records the subscriptions and calls them inline, as the in-process bus does."""

    def __init__(self) -> None:
        self.subscriptions: dict[str, list] = {}

    def subscribe(self, event_type, handler) -> None:
        self.subscriptions.setdefault(event_type, []).append(handler)

    def publish(self, event) -> None:
        for handler in self.subscriptions.get(event.event_type, ()):
            handler(event)


def _event(event_type: str):
    return new_event(event_type, {}, source="test")


@pytest.fixture
def pools(monkeypatch):
    """Both pools replaced by one-worker, one-job ones, so one blocked job fills a pool."""
    quick = core_local_pool.BoundedPool("event-subscriber", workers=1, max_pending=1)
    network = core_local_pool.BoundedPool("enrichment-subscriber", workers=1, max_pending=1)
    monkeypatch.setattr(runtime_module_registry, "_deferred_pool", quick)
    monkeypatch.setattr(runtime_module_registry, "_enrichment_pool", network)
    release = threading.Event()
    yield quick, network, release
    release.set()
    quick.shutdown(wait=True)
    network.shutdown(wait=True)


def _register(monkeypatch, event_type: str, *, quick, network) -> _Bus:
    module = runtime_module_registry.RuntimeModule(
        name="probe",
        register_bus=lambda events: events.subscribe(event_type, quick),
        register_bus_enrichment=lambda events: events.subscribe(event_type, network),
    )
    monkeypatch.setattr(runtime_module_registry, "MODULES", (module,))
    bus = _Bus()
    runtime_module_registry.register_bus_subscribers(bus)
    return bus


class TestSeparatePools:
    def test_with_the_network_pool_full_a_quick_subscriber_still_runs_and_the_drop_names_the_pool(
        self, pools, monkeypatch, caplog
    ):
        _quick, network, release = pools
        network.submit(release.wait, 30)
        ran = threading.Event()
        lookups = MagicMock()
        bus = _register(monkeypatch, activity_events.ACTIVITY_CREATED, quick=lambda _event: ran.set(), network=lookups)

        with caplog.at_level("WARNING"):
            bus.publish(_event(activity_events.ACTIVITY_CREATED))

        assert ran.wait(10)
        lookups.assert_not_called()
        [dropped] = [record for record in caplog.records if record.getMessage().startswith("Dropped")]
        assert "enrichment-subscriber pool is full" in dropped.getMessage()

    def test_a_network_subscriber_runs_on_the_network_pool(self, pools, monkeypatch):
        names: dict[str, str] = {}
        done = [threading.Event(), threading.Event()]

        def record(key, event):
            def handler(_event):
                names[key] = threading.current_thread().name
                event.set()

            return handler

        bus = _register(
            monkeypatch,
            activity_events.ACTIVITY_CREATED,
            quick=record("quick", done[0]),
            network=record("network", done[1]),
        )

        bus.publish(_event(activity_events.ACTIVITY_CREATED))

        assert all(event.wait(10) for event in done)
        assert names["quick"].startswith("event-subscriber")
        assert names["network"].startswith("enrichment-subscriber")

    @pytest.mark.parametrize("event_type", [ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED])
    def test_a_catch_up_waits_for_a_slot_instead_of_being_dropped(self, pools, monkeypatch, event_type):
        _quick, network, release = pools
        network.submit(release.wait, 30)
        ran = threading.Event()
        bus = _register(monkeypatch, event_type, quick=lambda _event: None, network=lambda _event: ran.set())
        threading.Timer(0.2, release.set).start()

        bus.publish(_event(event_type))

        assert ran.wait(10)

    def test_both_pools_are_shut_down(self, monkeypatch):
        released = []
        for name in ("_deferred_pool", "_enrichment_pool"):
            pool = MagicMock()
            pool.shutdown.side_effect = lambda name=name: released.append(name)
            monkeypatch.setattr(runtime_module_registry, name, pool)

        runtime_module_registry.shutdown_deferred_subscribers()

        assert released == ["_deferred_pool", "_enrichment_pool"]
