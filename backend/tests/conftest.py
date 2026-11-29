import contextlib
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from importlib import import_module
from unittest.mock import MagicMock

import httpx2
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from filelock import FileLock
from sqlalchemy import CursorResult
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import modules.auth.access_tokens.service as auth_token_manager
import modules.auth.authentication.dependencies as authentication_dependencies
import modules.auth.constants as auth_constants
import modules.auth.contracts as auth_contracts
import modules.auth.credentials.integration_service as auth_password_hasher
import modules.auth.dependencies as auth_dependencies
import modules.auth.mfa.dependencies as auth_mfa_dependencies
import modules.auth.security_generation.integration_service as security_generation_integration
import modules.server_settings.contracts as server_settings_contracts
import modules.users.users.schema as user_schema
from tests._helpers.auth import MOCK_USER_ID, OTHER_USER_ID
from tests._helpers.security_generation import FakeSecurityGenerations

#: The id of the session the test app's overridden principal and token overrides carry.
MOCK_SESSION_ID = uuid.UUID("00000000-0000-4000-8000-0000000000a1")

#: Markers of the tests that reset a shared external resource: the ``postgres`` tests drop the schema of one
#: database, the ``distributed`` tests also flush one Redis database and empty one S3 bucket.
_SHARED_RESOURCE_MARKERS = ("postgres", "distributed")


@pytest.fixture(autouse=True)
def _shared_resource_lock(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Run a test that resets a shared external resource only while it holds a lock every ``-n`` worker shares.

    Autouse fixtures are set up first and torn down last, so the lock also covers the test's database, Redis and S3
    fixtures. The lock file sits in the temporary directory that all workers of one run share.
    """
    if not any(request.node.get_closest_marker(marker) for marker in _SHARED_RESOURCE_MARKERS):
        yield
        return
    with FileLock(tmp_path_factory.getbasetemp().parent / "shared-resources.lock"):
        yield


# Variables and constants
DEFAULT_ROUTER_MODULES = [
    "session.router",
    "modules.health.health_sleep.router",
    "modules.health.health_steps.router",
    "modules.health.health_targets.router",
    "modules.health.health_weight.router",
    "modules.users.users_goals.router",
    "modules.auth.account_security.api_keys_router",
    "modules.auth.account_security.devices_router",
    "modules.auth.account_security.admin_api_keys_router",
]

PUBLIC_ROUTER_MODULES = [
    "modules.server_settings.public_router",
]


@pytest.fixture(autouse=True)
def _no_breach_range_requests(monkeypatch):
    """Keep a test from reaching the real breach range API: every range request answers with no matches.

    A test of the breached-password check patches ``httpx2.get`` itself.
    """

    def no_matches(url, *_args, **_kwargs):
        return httpx2.Response(200, text="", request=httpx2.Request("GET", url))

    monkeypatch.setattr(httpx2, "get", no_matches)


@pytest.fixture(autouse=True)
def _publish_local_platform(tmp_path):
    """Publish a fresh in-process ``Platform`` for every test.

    The auth/garmin/websocket store singletons resolve ``platform.state`` lazily
    through ``jasil.runtime`` (production sets it at startup). A fresh platform
    per test keeps the in-memory state isolated, and ``reset_all`` clears every
    other process-wide slot JASIL installs so one test cannot leak into the next.
    The ORM mapping is deliberately left alone — ``core.database`` maps it once
    at import and the model modules capture the base then.

    The audit catalog is registered as the entrypoints register it, with writes
    off: ``jasil.testing.capture_audit`` still sees every row, and no test needs
    the audit tables or a database for its own session.
    """
    import jasil.settings as jasil_settings
    import jasil.testing as jasil_testing

    import module_registry as runtime_module_registry

    platform = jasil_testing.install_test_platform(
        tmp_path, settings=jasil_settings.JasilSettings(audit=jasil_settings.AuditSettings(enabled=False))
    )
    runtime_module_registry.configure_audit()
    yield platform
    jasil_testing.reset_all()


@pytest.fixture(autouse=True)
def security_generations(monkeypatch) -> FakeSecurityGenerations:
    """Replace the account security generations with an in-memory store, so a mocked session can stamp and check.

    The tests of the generations themselves and the PostgreSQL tests override this fixture to use the real ones.
    """
    fake = FakeSecurityGenerations()
    monkeypatch.setattr(security_generation_integration, "current_generation", fake.current_generation)
    monkeypatch.setattr(security_generation_integration, "stage_bump", fake.stage_bump)
    monkeypatch.setattr(security_generation_integration, "matches_locked", fake.matches_locked)
    return fake


@pytest.fixture
def password_hasher() -> auth_password_hasher.PasswordHasher:
    """
    Creates and returns an instance of auth_password_hasher.PasswordHasher using the get_password_hasher function.

    Returns:
        auth_password_hasher.PasswordHasher: An instance of the password hasher utility.
    """
    return auth_password_hasher.get_password_hasher()


@pytest.fixture
def session_policy() -> server_settings_contracts.SessionPolicy:
    """The default session policy: 15-minute access, 7-day refresh, no idle timeout, 30-day absolute timeout."""
    return server_settings_contracts.SessionPolicy(
        access_token_ttl=timedelta(minutes=15),
        refresh_token_ttl=timedelta(days=7),
        idle_timeout=None,
        absolute_timeout=timedelta(hours=720),
        api_key_max_lifetime=timedelta(days=365),
    )


@pytest.fixture
def token_manager() -> auth_token_manager.TokenManager:
    """A token manager with one test key for access tokens and another for refresh tokens."""
    return auth_token_manager.TokenManager(
        access_keys=["test-access-key-for-testing-only-min-32-chars"],
        refresh_keys=["test-refresh-key-for-testing-only-min-32-chars"],
    )


@pytest.fixture
def mock_db() -> MagicMock:
    """
    Creates and returns a MagicMock object that mimics the interface of a SQLAlchemy Session.

    Returns:
        MagicMock: A mock object with the specification of a SQLAlchemy Session.
    """
    db = MagicMock(spec=Session)
    # A DML statement yields a CursorResult, which carries the row count; it also answers every Result read.
    db.execute.return_value = MagicMock(spec=CursorResult)
    # A real savepoint rolls back and re-raises; a bare mock context manager would swallow the error.
    db.begin_nested.return_value.__exit__.return_value = False
    return db


@pytest.fixture
def sample_user_read() -> user_schema.UserRead:
    """
    Creates and returns a sample instance of UserRead for testing purposes.

    Returns:
        user_schema.UserRead: A sample user object with predefined attributes.
    """
    return user_schema.UserRead(
        id=MOCK_USER_ID,
        name="Test User",
        username="testuser",
        email="test@example.com",
        active=True,
        access_type=user_schema.UserAccessType.REGULAR.value,
    )


@pytest.fixture
def sample_inactive_user():
    """
    Creates and returns a sample inactive user instance for testing purposes.

    Returns:
        user_schema.UserRead: An instance representing an inactive user with predefined attributes.
    """
    return user_schema.UserRead(
        id=OTHER_USER_ID,
        name="Inactive User",
        username="inactive",
        email="inactive@example.com",
        active=False,
        access_type=user_schema.UserAccessType.REGULAR.value,
    )


@pytest.fixture
def mock_request() -> Request:
    """
    Creates and returns a mock Request object with predefined headers and client host.

    Returns:
        Request: A MagicMock instance mimicking a Request object, with custom headers and client host set for testing
            purposes.
    """
    mock_req = MagicMock(spec=Request)
    mock_req.headers = {
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "X-Client-Type": "web",
    }
    mock_req.client = MagicMock()
    mock_req.client.host = "127.0.0.1"
    return mock_req


def _include_router_if_exists(app: FastAPI, dotted: str):
    """
    Attempts to import a module by its dotted path and include its 'router' attribute in the given FastAPI app if
    present.

    Args:
        app (FastAPI): The FastAPI application instance to which the router should be added.
        dotted (str): The dotted path of the module to import (e.g., 'myapp.api.v1.users').

    Notes:
        - If the module does not exist or does not have a 'router' attribute, the function silently ignores the error.
        - This is useful for conditionally including routers in a modular FastAPI project.
        - For health_weight router, adds /health_weight prefix to match expected test URLs
    """
    with contextlib.suppress(Exception):
        mod = import_module(dotted)
        router = getattr(mod, "router", None)
        if router is not None:
            if dotted == "modules.health.health_sleep.router":
                app.include_router(router, prefix="/health_sleep")
            elif dotted == "modules.health.health_steps.router":
                app.include_router(router, prefix="/health_steps")
            elif dotted == "modules.health.health_targets.router":
                app.include_router(router, prefix="/health/targets")
            elif dotted == "modules.health.health_weight.router":
                app.include_router(router, prefix="/health_weight")
            elif dotted == "modules.users.users_goals.router":
                app.include_router(router, prefix="/user_goals")
            elif dotted == "modules.auth.account_security.api_keys_router":
                app.include_router(router, prefix="/api-keys")
            elif dotted == "modules.auth.account_security.devices_router":
                app.include_router(router, prefix="/devices")
            elif dotted == "modules.auth.account_security.admin_api_keys_router":
                app.include_router(router, prefix="/users")
            elif dotted == "modules.server_settings.public_router":
                app.include_router(router, prefix="/server_settings/public")
            else:
                app.include_router(router)


def _override_if_exists(app: FastAPI, dotted: str, attr: str, override_callable):
    """
    Overrides a FastAPI dependency if it exists in the specified module.

    Args:
        app (FastAPI): The FastAPI application instance where the dependency override will be applied.
        dotted (str): The dotted path to the module containing the dependency provider.
        attr (str): The attribute name of the dependency provider within the module.
        override_callable (Callable): The callable to use as the override for the dependency.

    Returns:
        Optional[Callable]: The original provider if it exists and was overridden, otherwise None.

    Notes:
        - If the module or attribute does not exist, or any exception occurs, the function silently fails and returns
          None.
    """
    with contextlib.suppress(Exception):
        mod = import_module(dotted)
        provider = getattr(mod, attr, None)
        if provider is not None:
            app.dependency_overrides[provider] = override_callable
            return provider
    return None


@pytest.fixture
def fast_api_app(password_hasher, token_manager, mock_db) -> FastAPI:
    """
    Creates and configures a FastAPI application instance for testing purposes.
    This function sets up the FastAPI app with test-specific dependency overrides,
    including password hasher, token manager, and a mock database. It also injects
    a fake in-memory store for pending multi-factor authentication (MFA) attempts,
    and includes any default routers specified in the configuration.
        password_hasher: An object or callable used to hash passwords, typically a mock for testing.
        token_manager: An object or callable responsible for managing authentication tokens, typically a mock for
            testing.
        mock_db: A mock database session or connection to be used in place of the real database during tests.
        FastAPI: A configured FastAPI application instance with all test dependencies and routers included.
    """

    app = FastAPI()
    core_exceptions.register_exception_handlers(app)

    # Include any routers you have configured
    for dotted in DEFAULT_ROUTER_MODULES:
        _include_router_if_exists(app, dotted)

    # Include server_settings router with prefix
    _include_router_if_exists(app, "modules.server_settings.router")
    with contextlib.suppress(Exception):
        mod = import_module("modules.server_settings.router")
        router = getattr(mod, "router", None)
        if router is not None:
            app.include_router(router, prefix="/server_settings")

    app.state._client_type = "web"

    def _client_type_override():
        return app.state._client_type

    class FakePendingMFAStore:
        """
        A fake in-memory store for tracking pending multi-factor authentication (MFA) login attempts.
        Primarily used for testing purposes to simulate the behavior of a pending MFA store.

        Attributes:
            calls (list): The user ID of each call to add_pending_login.
            _store (dict): Internal storage mapping challenges to user IDs for pending logins.

        Methods:
            add_pending_login(user_id):
            get_pending_login(challenge):
            claim_pending_login(challenge):
            delete_pending_login(challenge):
            clear_all():
        """

        def __init__(self):
            """
            Initializes the object and creates an empty list to store call records.
            """
            self.calls = []
            self._store = {}

        def add_pending_login(self, pending):
            """
            Adds a pending login and returns the challenge that names it.

            Args:
                pending (PendingLogin): The login that waits for its second factor.

            Returns:
                str: The challenge.
            """
            challenge = f"challenge-{len(self.calls)}"
            self.calls.append(pending.user_id)
            self._store[challenge] = pending
            return challenge

        def get_pending_login(self, username: str):
            """
            Retrieve the pending login information for a given username.

            Args:
                username (str): The username to look up.

            Returns:
                Any: The pending login information associated with the username, or None if not found.
            """
            return self._store.get(username)

        def claim_pending_login(self, username: str):
            """
            Retrieve and remove the pending login information for a username.

            Args:
                username (str): The username to claim.

            Returns:
                Any: The pending login information, or None if not found.
            """
            return self._store.pop(username, None)

        def delete_pending_login(self, username: str):
            """
            Removes the pending login entry for the specified username from the internal store.

            Args:
                username (str): The username whose pending login entry should be deleted.

            Returns:
                None
            """
            if username in self._store:
                del self._store[username]

        def record_wrong_code(self, challenge: str) -> bool:
            """
            Leave the challenge live; the cap is covered against the real store.

            Args:
                challenge (str): The challenge the wrong code was presented with.

            Returns:
                bool: Always False.
            """
            return False

        def clear_all(self):
            """
            Clears all pending login entries from the internal store.
            """
            self._store.clear()
            self.calls.clear()

    fake_store = FakePendingMFAStore()
    app.state.fake_store = fake_store

    # Create mock values for security dependencies
    app.state.mock_access_token = "mock_access_token"
    app.state.mock_refresh_token = "mock_refresh_token"
    app.state.mock_user_id = MOCK_USER_ID
    app.state.mock_session_id = MOCK_SESSION_ID

    # Security dependency overrides for testing authenticated endpoints
    def _mock_validate_access_token():
        """Mock validation that always passes"""
        return None

    def _mock_validate_refresh_token():
        """Mock validation that always passes"""
        return None

    def _mock_get_principal():
        """Return a signed-in caller holding every scope"""
        return auth_contracts.Principal(
            user_id=app.state.mock_user_id,
            username="mock-user",
            email="mock-user@example.com",
            is_active=True,
            is_superuser=False,
            scopes=frozenset(auth_constants.ADMIN_ACCESS_SCOPE),
            credential=auth_contracts.AccessTokenCred(session_id=app.state.mock_session_id),
        )

    def _mock_get_refresh_token():
        """Return mock refresh token"""
        return app.state.mock_refresh_token

    def _mock_get_sub_from_access_token():
        """Return mock user ID from access token"""
        return app.state.mock_user_id

    def _mock_get_sid_from_access_token():
        """Return mock session ID from access token"""
        return app.state.mock_session_id

    def _mock_get_sub_from_refresh_token():
        """Return mock user ID from refresh token"""
        return app.state.mock_user_id

    def _mock_get_sid_from_refresh_token():
        """Return mock session ID from refresh token"""
        return app.state.mock_session_id

    def _mock_get_exp_from_refresh_token():
        """Return a mock expiry from refresh token"""
        return datetime.now(UTC) + timedelta(days=7)

    def _mock_get_and_return_refresh_token():
        """Return mock refresh token"""
        return app.state.mock_refresh_token

    def _mock_check_scopes():
        """Mock scope check that always passes"""
        return None

    app.dependency_overrides[authentication_dependencies.get_client_type] = _client_type_override
    app.dependency_overrides[auth_mfa_dependencies.get_pending_mfa_store] = lambda: fake_store

    # Override auth-internal dependencies for auth router endpoint tests.
    app.dependency_overrides[authentication_dependencies.validate_refresh_token] = _mock_validate_refresh_token
    app.dependency_overrides[auth_dependencies.get_principal] = _mock_get_principal
    app.dependency_overrides[authentication_dependencies.get_refresh_token] = _mock_get_refresh_token
    app.dependency_overrides[auth_dependencies.get_current_user_id] = _mock_get_sub_from_access_token
    app.dependency_overrides[auth_dependencies.get_sid_from_access_token] = _mock_get_sid_from_access_token
    app.dependency_overrides[authentication_dependencies.get_sub_from_refresh_token] = _mock_get_sub_from_refresh_token
    app.dependency_overrides[authentication_dependencies.get_sid_from_refresh_token] = _mock_get_sid_from_refresh_token
    app.dependency_overrides[authentication_dependencies.get_exp_from_refresh_token] = _mock_get_exp_from_refresh_token
    app.dependency_overrides[authentication_dependencies.get_and_return_refresh_token] = (
        _mock_get_and_return_refresh_token
    )
    app.dependency_overrides[auth_dependencies.check_scopes] = _mock_check_scopes

    # Override public auth dependencies used by non-auth routers
    app.dependency_overrides[auth_dependencies.authenticate] = _mock_validate_access_token

    # Generic overrides
    _override_if_exists(
        app,
        "modules.auth.credentials.integration_service",
        "get_password_hasher",
        lambda: password_hasher,
    )
    _override_if_exists(
        app, "modules.auth.access_tokens.integration_service", "get_token_manager", lambda: token_manager
    )
    _override_if_exists(app, "session.auth_token_manager", "get_token_manager", lambda: token_manager)
    _override_if_exists(app, "core.database", "get_db", lambda: mock_db) or _override_if_exists(
        app, "core_database", "get_db", lambda: mock_db
    ) or _override_if_exists(app, "app.core.database", "get_db", lambda: mock_db)

    return app


@pytest.fixture
def fast_api_client(fast_api_app: FastAPI) -> TestClient:
    """
    Creates and returns a TestClient instance for the given FastAPI application.

    Args:
        fast_api_app (FastAPI): The FastAPI application instance to test.

    Returns:
        TestClient: A test client for making requests to the FastAPI app during testing.
    """
    return TestClient(fast_api_app)


@pytest.fixture
def set_client_type_web(fast_api_app: FastAPI):
    """
    Sets the client type of the FastAPI application to "web".

    Args:
        fast_api_app (FastAPI): The FastAPI application instance.

    Returns:
        str: The client type that was set ("web").
    """
    fast_api_app.state._client_type = "web"
    return fast_api_app.state._client_type


@pytest.fixture
def set_client_type_mobile(fast_api_app: FastAPI):
    """
    Sets the client type of the given FastAPI application to "mobile".

    Args:
        fast_api_app (FastAPI): The FastAPI application instance whose client type is to be set.

    Returns:
        str: The value of the client type after setting it to "mobile".
    """
    fast_api_app.state._client_type = "mobile"
    return fast_api_app.state._client_type


@pytest.fixture
def fast_api_app_public(password_hasher, token_manager, mock_db) -> FastAPI:
    """
    Creates and configures a FastAPI application instance for testing public endpoints.

    This fixture is similar to fast_api_app but includes public routers that
    don't require authentication.

    Args:
        password_hasher: An object or callable used to hash passwords.
        token_manager: An object or callable responsible for managing authentication tokens.
        mock_db: A mock database session or connection.

    Returns:
        FastAPI: A configured FastAPI application instance for public endpoint testing.
    """
    app = FastAPI()

    # Include public routers
    for dotted in PUBLIC_ROUTER_MODULES:
        _include_router_if_exists(app, dotted)

    # Generic overrides
    _override_if_exists(
        app,
        "modules.auth.credentials.integration_service",
        "get_password_hasher",
        lambda: password_hasher,
    )
    _override_if_exists(
        app, "modules.auth.access_tokens.integration_service", "get_token_manager", lambda: token_manager
    )
    _override_if_exists(app, "core.database", "get_db", lambda: mock_db) or _override_if_exists(
        app, "core_database", "get_db", lambda: mock_db
    ) or _override_if_exists(app, "app.core.database", "get_db", lambda: mock_db)

    return app


@pytest.fixture
def fast_api_client_public(fast_api_app_public: FastAPI) -> TestClient:
    """
    Creates and returns a TestClient instance for public endpoints.

    Args:
        fast_api_app_public (FastAPI): The FastAPI application instance configured
            for public endpoints.

    Returns:
        TestClient: A test client for making requests to public endpoints.
    """
    return TestClient(fast_api_app_public)
