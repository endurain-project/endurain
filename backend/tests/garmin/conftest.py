"""Fixtures shared by the Garmin Connect tests: a fake Garmin Connect account, linked users and the module's pools."""

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import jasil.runtime as jasil_runtime
import jasil.testing as jasil_testing
import pytest
from jasil.providers import StateBackendUnavailableError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

import core.local_pool as core_local_pool
import core.sync_runner as core_sync_runner
import modules.garmin.link_service as garmin_link_service
import modules.garmin.link_state_store as garmin_link_state_store
import modules.garmin.mfa_code_store as garmin_mfa_code_store
import modules.garmin.models as garmin_models
import modules.garmin.sync_service as garmin_sync_service
import modules.garmin.sync_state_store as garmin_sync_state_store
import modules.garmin.token_utils as garmin_token_utils
import modules.notifications.models as notifications_models
import modules.users.users.schema as users_schema
from tests._factories import garmin as garmin_factories
from tests._factories.users import make_user
from tests._helpers.pools import DrainedPool


class UnavailableState:
    """A ``StateProvider`` whose backend is down: every operation raises ``StateBackendUnavailableError``."""

    def __getattr__(self, name: str) -> Callable[..., Any]:
        def refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise StateBackendUnavailableError("down")

        return refuse


@pytest.fixture
def account(monkeypatch) -> garmin_factories.GarminAccount:
    """A Garmin Connect account every client the module builds talks to."""
    return garmin_factories.GarminAccount().install(monkeypatch)


@pytest.fixture
def make_linked(committed_sessions) -> Callable[..., users_schema.UserRead]:
    """Return a function that commits a user with Garmin Connect linked, with the options of ``link_garmin``."""

    def make(**link_options: Any) -> users_schema.UserRead:
        with committed_sessions() as db:
            user = make_user(db, timezone="UTC")
            garmin_factories.link_garmin(db, user.id, **link_options)
            db.commit()
        return user

    return make


@pytest.fixture
def linked(make_linked) -> users_schema.UserRead:
    """A committed user with Garmin Connect linked."""
    return make_linked()


@pytest.fixture
def key_linked(committed_sessions) -> users_schema.UserRead:
    """A committed user with Garmin Connect linked with the personal API key ``garmin_factories.API_KEY``."""
    with committed_sessions() as db:
        user = make_user(db, timezone="UTC")
        garmin_factories.link_garmin_api_key(db, user.id)
        db.commit()
    return user


@pytest.fixture
def personal_api(monkeypatch) -> garmin_factories.PersonalApiNetwork:
    """The Garmin Connect Personal API every client of a key-linked account talks to."""
    return garmin_factories.PersonalApiNetwork().install(monkeypatch)


@pytest.fixture
def unlinked(committed_sessions) -> users_schema.UserRead:
    """A committed user who has not linked Garmin Connect."""
    with committed_sessions() as db:
        user = make_user(db, timezone="UTC")
        db.commit()
    return user


@pytest.fixture
def mfa_codes() -> garmin_mfa_code_store.GarminMFACodeStore:
    """The MFA code store over the platform state, as the routes build it."""
    return garmin_mfa_code_store.GarminMFACodeStore(jasil_runtime.get_state())


@pytest.fixture
def link_states() -> garmin_link_state_store.GarminLinkStateStore:
    """The link state store over the platform state, as the routes build it."""
    return garmin_link_state_store.GarminLinkStateStore(jasil_runtime.get_state())


@pytest.fixture
def sync_states() -> garmin_sync_state_store.GarminSyncStateStore:
    """The sync state store over the platform state, as the routes build it."""
    return garmin_sync_state_store.GarminSyncStateStore(jasil_runtime.get_state())


@pytest.fixture
def rate_limits():
    """The rate-limit store over the platform state, as the routes build it."""
    return garmin_factories.rate_limits()


@pytest.fixture
def hints() -> list[tuple[str, dict]]:
    """The realtime hints pushed during the test, as ``(key, hint)`` in order."""
    return jasil_testing.capture_hints(jasil_runtime.get_active_platform())


@pytest.fixture
def no_waiting(monkeypatch) -> list[float]:
    """Make ``time.sleep`` return at once and record the waits, so a test never waits on the real clock."""
    waits: list[float] = []
    monkeypatch.setattr(time, "sleep", waits.append)
    return waits


class BlockedPools:
    """Builds pools whose jobs hold their slot until ``release`` is set.

    Attributes:
        release: Set to let every held job finish.
    """

    def __init__(self) -> None:
        """Start with no pool and the jobs held."""
        self.release = threading.Event()
        self.pools: list[DrainedPool] = []

    def __call__(self, max_pending: int) -> DrainedPool:
        """Build a pool of the given size, with one worker per slot.

        Args:
            max_pending: Jobs the pool holds at once.

        Returns:
            The pool.
        """
        pool = DrainedPool("test-garmin", workers=max_pending, max_pending=max_pending)
        self.pools.append(pool)
        return pool

    def with_held_worker(self, max_pending: int) -> DrainedPool:
        """Build a one-worker pool whose worker is held, so the jobs submitted next wait queued.

        Args:
            max_pending: Jobs the pool holds at once, the held one included.

        Returns:
            The pool.
        """
        pool = DrainedPool("test-garmin", workers=1, max_pending=max_pending)
        self.pools.append(pool)
        pool.submit(self.release.wait, 10)
        return pool


@pytest.fixture
def blocked_pool(committed_sessions) -> Iterator[BlockedPools]:
    """Build pools whose jobs hold their slot until the test releases them; drained before the database is reset."""
    pools = BlockedPools()
    yield pools
    pools.release.set()
    for pool in pools.pools:
        pool.shutdown(wait=True)


class _ClosedPool(core_local_pool.BoundedPool):
    """A pool whose executor is gone, as it is when the interpreter shuts down: it has room but runs nothing."""

    def submit_waiting(self, wait_seconds, run, /, *args, **kwargs):
        raise RuntimeError("cannot schedule new futures after shutdown")


@pytest.fixture
def closed_pool() -> core_local_pool.BoundedPool:
    """A pool that has room and refuses every job with the error an executor raises once it is shut down."""
    return _ClosedPool("test-garmin-closed", workers=1, max_pending=10)


@pytest.fixture
def link_pool(committed_sessions, monkeypatch) -> Iterator[DrainedPool]:
    """The module's login pool, replaced by a drainable one of its shape and shut down before the database is reset."""
    pool = DrainedPool(
        "test-garmin-link",
        workers=core_sync_runner.MAX_CONCURRENT_LINKS,
        max_pending=core_sync_runner.MAX_CONCURRENT_LINKS,
    )
    monkeypatch.setattr(garmin_link_service, "_link_pool", pool)
    yield pool
    pool.shutdown(wait=True)


@pytest.fixture
def sync_pool(committed_sessions, monkeypatch) -> Iterator[DrainedPool]:
    """The module's sync pool, replaced by a drainable one of its shape and shut down before the database is reset."""
    pool = DrainedPool(
        "test-garmin-sync",
        workers=core_sync_runner.LOCAL_SYNC_WORKERS,
        max_pending=core_sync_runner.MAX_PENDING_LOCAL_SYNCS,
    )
    monkeypatch.setattr(garmin_sync_service, "_sync_pool", pool)
    yield pool
    pool.shutdown(wait=True)


def stored_token(sessions: sessionmaker[Session], user_id: uuid.UUID) -> dict[str, Any] | None:
    """Read a user's stored Garmin Connect token back in a new session.

    Args:
        sessions: The application's session factory.
        user_id: The token's owner.

    Returns:
        The token as stored (secrets encrypted), or ``None`` when Garmin Connect is not linked.
    """
    with sessions() as db:
        return db.scalars(
            select(garmin_models.GarminLinks.token).where(garmin_models.GarminLinks.user_id == user_id)
        ).one()


def stored_access_token(sessions: sessionmaker[Session], user_id: uuid.UUID) -> str | None:
    """Read a user's stored access token back and decrypt it, or ``None`` when Garmin Connect is not linked."""
    token = stored_token(sessions, user_id)
    return None if token is None else _decrypted(token)["di_token"]


def _decrypted(token: dict[str, Any]) -> dict[str, Any]:
    import json

    return json.loads(garmin_token_utils.deserialize_garmin_token(token))


def notifications_of(sessions: sessionmaker[Session], user_id: uuid.UUID) -> list[notifications_models.Notification]:
    """List a user's committed notifications, oldest first."""
    with sessions() as db:
        return list(
            db.scalars(
                select(notifications_models.Notification)
                .where(notifications_models.Notification.user_id == user_id)
                .order_by(notifications_models.Notification.created_at)
            )
        )
