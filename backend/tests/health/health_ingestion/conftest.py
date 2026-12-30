"""A provider no module knows, registered only for the test, and the health sync's state and pools."""

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date

import jasil.runtime as jasil_runtime
import jasil.testing as jasil_testing
import pytest

import core.sync_range as core_sync_range
import modules.health.health_ingestion.contracts as health_ingestion_contracts
import modules.health.health_ingestion.provider_registry as health_ingestion_provider_registry
import modules.health.health_ingestion.sync_service as health_ingestion_sync_service
import modules.health.health_ingestion.sync_state_store as health_ingestion_sync_state_store
import modules.health.health_steps.contracts as health_steps_contracts
import modules.users.users.schema as users_schema
from tests._factories.users import make_user
from tests._helpers.pools import BlockedPools, DrainedPool

#: The fake provider's name, which no code but these tests holds.
PROVIDER = "acme"


class FakeProvider:
    """A health provider that answers 1000 steps a day, or what the test says.

    Attributes:
        linked: The ids of the users who linked it.
        opened: How many times an account was opened.
        windows: The windows it was asked for, in order.
        failures: What it raises for a window, after what ``batches`` holds for it, by the window's first day;
            ``None`` stands for any window.
        batches: What it answers for a window, by its first day, in place of the steps.
        on_window: Called with the first day of each window it is asked for, before it answers.
    """

    def __init__(self) -> None:
        """Start with no linked user."""
        self.linked: list[uuid.UUID] = []
        self.opened = 0
        self.windows: list[tuple[date, date]] = []
        self.failures: dict[date | None, Exception] = {}
        self.batches: dict[date, health_ingestion_contracts.HealthBatch] = {}
        self.on_window: Callable[[date], None] = lambda _first_day: None

    @contextmanager
    def open_account(self, user_id: uuid.UUID) -> Iterator[Callable[[date, date], Iterator]]:
        """Open a linked user's account, and refuse any other."""
        if user_id not in self.linked:
            raise health_ingestion_contracts.HealthAccountUnavailableError
        self.opened += 1
        yield self._fetch_window

    def _fetch_window(self, first_day: date, last_day: date) -> Iterator[health_ingestion_contracts.HealthBatch]:
        self.windows.append((first_day, last_day))
        self.on_window(first_day)
        failure = self.failures.get(first_day) or self.failures.get(None)
        if first_day in self.batches:
            yield self.batches[first_day]
        if failure is not None:
            raise failure
        if first_day not in self.batches:
            steps = health_steps_contracts.HealthStepsImport(date=first_day, steps=1000)
            yield health_ingestion_contracts.HealthBatch(steps=[steps])

    def linked_user_ids(self, after_id: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
        """Page through the linked users."""
        return [user_id for user_id in sorted(self.linked) if after_id is None or user_id > after_id][:limit]


@pytest.fixture
def provider(monkeypatch) -> FakeProvider:
    """The only registered health provider, which takes 28 days a call and has 3 recent days."""
    fake = FakeProvider()
    monkeypatch.setattr(health_ingestion_provider_registry, "_providers", {})
    health_ingestion_provider_registry.register(
        health_ingestion_contracts.HealthProvider(
            name=PROVIDER,
            open_account=fake.open_account,
            linked_user_ids=fake.linked_user_ids,
            window=core_sync_range.WindowLimit(28),
            recent_days=3,
        )
    )
    return fake


@pytest.fixture
def make_linked(committed_sessions, provider):
    """Return a function that commits a user who linked the provider."""

    def make() -> users_schema.UserRead:
        with committed_sessions() as db:
            user = make_user(db, timezone="UTC")
            db.commit()
        provider.linked.append(user.id)
        return user

    return make


@pytest.fixture
def linked(make_linked) -> users_schema.UserRead:
    """A committed user who linked the provider."""
    return make_linked()


@pytest.fixture
def states() -> health_ingestion_sync_state_store.HealthSyncStateStore:
    """The sync state store over the platform state, as the routes build it."""
    return health_ingestion_sync_state_store.HealthSyncStateStore(jasil_runtime.get_state())


@pytest.fixture
def hints() -> list[tuple[str, dict]]:
    """The realtime hints pushed during the test, as ``(key, hint)`` in order."""
    return jasil_testing.capture_hints(jasil_runtime.get_active_platform())


@pytest.fixture
def pool(committed_sessions, monkeypatch) -> Iterator[DrainedPool]:
    """The sync pool, replaced by a drainable one and shut down before the database is reset."""
    drained = DrainedPool("test-health-sync")
    monkeypatch.setattr(health_ingestion_sync_service, "_sync_pool", drained)
    yield drained
    drained.shutdown(wait=True)


@pytest.fixture
def held_pool(committed_sessions, monkeypatch) -> Iterator[BlockedPools]:
    """Return what builds sync pools whose jobs wait until the test releases them."""
    pools = BlockedPools()
    yield pools
    pools.release.set()
    for held in pools.pools:
        held.shutdown(wait=True)
