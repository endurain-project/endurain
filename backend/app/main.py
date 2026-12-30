"""FastAPI application entry point: lifespan and middleware wiring."""

import asyncio
import threading
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager

import jasil.audit as jasil_audit
import jasil.container as platform_container
import jasil.correlation as jasil_correlation
import jasil.jobs.registry as jobs_registry
import jasil.jobs.service as jobs_service
import jasil.lifecycle as jasil_lifecycle
import jasil.runtime as platform_runtime
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError

import bootstrap
import core.async_bridge as core_async_bridge
import core.config as core_config
import core.database as core_database
import core.docs_pages as core_docs_pages
import core.exceptions as core_exceptions
import core.idempotency as core_idempotency
import core.logger as core_logger
import core.middleware as core_middleware
import core.middleware_body_limit as core_middleware_body_limit
import core.middleware_request_id as core_middleware_request_id
import core.middleware_unstorable_text as core_middleware_unstorable_text
import core.network as core_network
import core.problem_details as core_problem_details
import core.rate_limit as core_rate_limit
import core.request_context as core_request_context
import core.scheduler as core_scheduler
import core.signing as core_signing
import migrations.startup as migrations_startup
import migrations.upgrade_middleware as migrations_upgrade_middleware
import module_registry as runtime_module_registry
import modules.auth.authentication.dependencies as auth_dependencies
import modules.server_settings.constants as server_settings_constants
import modules.server_settings.integration_service as server_settings_integration
from api import OPENAPI_SERVERS, OPENAPI_TAGS
from api import router as api_router
from core.database import SessionLocal
from core.database import engine as core_db_engine

logger = core_logger.get_logger(__name__)


async def _safe_run_async[T, **P](
    label: str,
    coro_func: Callable[P, Awaitable[T]],
    *args: P.args,
    **kwargs: P.kwargs,
) -> T | None:
    """Async variant of :func:`bootstrap.safe_run`."""
    try:
        return await coro_func(*args, **kwargs)
    except Exception as err:
        logger.error("Startup task failed", exc_info=err, extra=core_logger.context(task=label))
        return None


def _read_allowed_tile_domains() -> list[str]:
    """Read the CSP tile domains in a short-lived session.

    Returns:
        The built-in tile domains plus the configured custom tile server's.
    """
    with SessionLocal() as db:
        return server_settings_integration.get_allowed_tile_domains(db)


def _init_allowed_tile_domains(fastapi_app: FastAPI) -> None:
    """Populate ``app.state.allowed_tile_domains`` for CSP.

    The security-headers middleware re-reads it periodically, so an edit made in
    another process reaches this one too.

    Falls back to the built-in default provider list if
    the database lookup fails so the application can
    still serve requests with a safe CSP.
    """
    fastapi_app.state.allowed_tile_domains_loader = _read_allowed_tile_domains
    fastapi_app.state.allowed_tile_domains_read_at = time.monotonic()
    try:
        fastapi_app.state.allowed_tile_domains = _read_allowed_tile_domains()
        allowed_tile_domains = fastapi_app.state.allowed_tile_domains
        logger.info("Allowed tile domains", extra=core_logger.context(console=True, domains=allowed_tile_domains))
    except SQLAlchemyError as err:
        logger.error("Error initializing tile domains, using defaults", exc_info=err)
        # Fallback to built-in providers so CSP
        # remains restrictive but functional.
        fastapi_app.state.allowed_tile_domains = server_settings_constants.DEFAULT_ALLOWED_TILE_DOMAINS.copy()


async def _resolve_trusted_proxy_hostnames() -> dict[str, list[str]]:
    """Refresh TRUSTED_PROXIES hostnames at startup.

    Called during Phase 2 of startup (best-effort);
    :func:`_keep_trusted_proxy_hostnames_resolved` repeats it.

    Returns:
        Dictionary mapping hostnames to their resolved IP lists.
        Empty dict if no hostnames are configured or all fail.
    """
    return core_network.refresh_trusted_proxy_hostnames(
        force=True,
        log_success=True,
    )


async def _keep_trusted_proxy_hostnames_resolved() -> None:
    """Resolve the TRUSTED_PROXIES hostnames again every minute, until cancelled.

    A proxy container that restarts gets a new address. The addresses are kept in the memory of the process that
    checks its requests against them, so each API process refreshes its own, whoever runs the scheduler.
    """
    while True:
        await asyncio.sleep(core_network.TRUSTED_PROXY_HOSTNAME_REFRESH_SECONDS)
        await asyncio.to_thread(
            bootstrap.safe_run,
            "refresh_trusted_proxy_hostnames",
            core_network.refresh_trusted_proxy_hostnames,
            force=True,
        )


def attach_platform(fastapi_app: FastAPI, platform: platform_container.Platform) -> None:
    """Publish the platform and attach it to the application, with what its requests read from app state.

    Startup calls this once the platform is built; the tests call it on the application they build, so a request
    in a test resolves the same providers as one in production.

    Args:
        fastapi_app: The application to attach the platform to.
        platform: The platform its requests and background work resolve providers from.
    """
    fastapi_app.state.platform = platform
    # Published process-wide so background work (scheduler, Garmin login thread) that has no request can resolve
    # providers via jasil.runtime.
    platform_runtime.set_active_platform(platform)
    fastapi_app.state.storage_origin = core_signing.blob_origin()


async def startup_event(fastapi_app: FastAPI) -> None:
    """Run startup tasks in well-defined phases.

    Phase 1 (critical): schema migrations, or the wait
    for them, and the background scheduler. Failure
    aborts startup.

    Phase 2 (best-effort): third-party syncs, token
    purges, thumbnail generation, and CSP tile-domain
    initialisation. Each task is isolated so a single
    failure cannot prevent the backend from serving
    requests.

    With ``SCHEDULER_ENABLED=false`` the scheduler and the
    modules' startup tasks are left to the process of
    ``scheduler.py``.
    """
    logger.info("Backend startup event", extra=core_logger.context(console=True, version=core_config.API_VERSION))

    # Install the correlation source before the platform is built: the substrate logs as it builds.
    jasil_correlation.configure_provider(lambda: core_middleware_request_id.get_request_id() or None)

    # Build the platform substrate (providers + backends) and attach it to the application.
    platform = bootstrap.build_platform(core_config.settings)
    attach_platform(fastapi_app, platform)

    # Capture the running event loop so synchronous code (sync routes in the
    # threadpool, in-process event subscribers) can dispatch async I/O — e.g. a
    # websocket push — back onto it via core.async_bridge.
    core_async_bridge.capture_running_loop()

    # Install the contributors, activity providers and audit catalog, then register
    # every event-bus subscriber and durable-job handler through the shared app
    # composition root so the API and standalone worker cannot drift. The bus
    # subscribers (thumbnail, notification, HR-zone, geocoding) react to
    # activity.created / activity.deleted; the durable handlers are the same set keyed
    # by stable subscriber id (harmless when durable jobs are off, retryable
    # per-subscriber when on). Each durable subscriber that writes durable derived
    # state declares a reconciliation net (scheduled backfill) in that module.
    runtime_module_registry.configure_application()
    runtime_module_registry.register_bus_subscribers(platform.events)
    runtime_module_registry.register_durable_handlers(jobs_registry.registry)

    # Phase 1: critical pre-flight tasks. Nothing consumes events or hints until the schema is current.
    if core_config.settings.MIGRATE_ON_STARTUP:
        # Every migration step runs under one lock.
        await migrations_startup.migrate_schema_and_data()

        # Publish the audit catalog for readers that cannot import this code, once its table exists. Only the process
        # that migrates does this, with every action registered: a shorter catalog would mark the rest deprecated.
        jasil_audit.sync_catalog()
    else:
        # The migration step (``migrate.py``) does both. The event is never set: the server handles the signals.
        await asyncio.to_thread(migrations_startup.wait_for_current_schema, threading.Event())

    # Start the event bus. No-op for the in-process bus (local); starts the
    # Redis Streams consumer thread in distributed mode.
    platform.events.start()

    # Subscribe this process to the realtime hint channel and start receiving: a hint
    # published by any replica or by the worker is pushed here when this process holds
    # the user's socket. The worker never does this; it only publishes.
    runtime_module_registry.register_realtime_subscribers(platform.realtime)
    platform.realtime.start()

    if core_config.settings.SCHEDULER_ENABLED:
        bootstrap.start_scheduler()
    else:
        logger.warning(
            "SCHEDULER_ENABLED=false: this API process runs no scheduled job, outbox relay or lease reaper. Run a "
            "scheduler (APP_ROLE=scheduler) or events will not become jobs and nothing repairs missed work.",
            extra=core_logger.context(console=True),
        )

    # Durable job processing (opt-in): start the in-process worker that drains processing_jobs. It can be turned off
    # (JOBS_RUN_IN_PROCESS_WORKER=false) when running dedicated worker processes.
    if core_config.settings.JOBS_ENABLED:
        if core_config.settings.JOBS_RUN_IN_PROCESS_WORKER:
            jobs_service.start_job_worker()
        else:
            logger.warning(
                "JOBS_ENABLED with JOBS_RUN_IN_PROCESS_WORKER=false: this API "
                "process will not drain the durable-job queue. Run a dedicated "
                "worker (APP_ROLE=worker) or jobs will accumulate unprocessed.",
                extra=core_logger.context(console=True),
            )
    elif core_config.settings.resolved_events_uri.startswith(("redis://", "rediss://", "unix://")):
        # A deployment on the Redis Streams bus (distributed, or multi-worker) with
        # durable jobs off delivers derived work best-effort: the bus has no
        # per-subscriber retry and no recovery of a crashed consumer's in-flight
        # events. This is advisory, NOT fatal — a subscriber with its own
        # reconciliation net (like the thumbnail backfill) is safe without durable
        # jobs, and JOBS_ENABLED is orthogonal to the capability wiring the boot
        # fail-fast validates, so it must not block startup of a valid deployment.
        logger.warning(
            "JOBS_ENABLED is false while the event bus is Redis Streams "
            "(multi-worker): derived work is delivered best-effort, "
            "with no per-subscriber retry and no recovery of a crashed consumer's "
            "in-flight events. Enable JOBS_ENABLED for durable, retryable delivery, "
            "or ensure every event subscriber has a reconciliation net (e.g. the "
            "thumbnail backfill).",
            extra=core_logger.context(console=True),
        )

    # Phase 2: best-effort background syncs and clean-up. Provider activity syncs
    # are queued per user by activity ingestion's startup task below, so startup
    # does not wait on every user's provider round trips.
    bootstrap.safe_run(
        "check_connection_budget",
        lambda: core_database.check_connection_budget(
            core_database.pool_processes(
                web_workers=core_config.settings.WEB_WORKERS, jobs_enabled=core_config.settings.JOBS_ENABLED
            )
        ),
    )

    if core_config.settings.SCHEDULER_ENABLED:
        bootstrap.run_startup_tasks()

    logger.info(
        "Initializing allowed tile domains for Content Security Policy", extra=core_logger.context(console=True)
    )
    _init_allowed_tile_domains(fastapi_app)

    logger.info("Resolving TRUSTED_PROXIES hostnames", extra=core_logger.context(console=True))
    await _safe_run_async("resolve_trusted_proxy_hostnames", _resolve_trusted_proxy_hostnames)

    logger.info(
        f"Allowed trusted proxies: {core_config.settings.TRUSTED_PROXIES}", extra=core_logger.context(console=True)
    )
    if core_config.settings._resolved_trusted_proxy_ips:
        logger.info(
            f"Resolved trusted proxy IPs: {sorted(core_config.settings._resolved_trusted_proxy_ips)}",
            extra=core_logger.context(console=True),
        )


def shutdown_event(fastapi_app: FastAPI) -> None:
    """Stop the event bus and scheduler and release DB resources on shutdown."""
    logger.info("Backend shutdown event", extra=core_logger.context(console=True))

    # Stop what calls into the platform before the platform itself: a scheduler tick or a pool job that runs
    # after it is released fails with "Platform is not initialized", and a tick in that window could restart a
    # pool that was just stopped. The scheduler goes first so nothing starts new work.
    core_scheduler.stop_scheduler()

    # Stop the subscriber pool and every module's in-process pools (each a no-op when it never started).
    runtime_module_registry.shutdown_module_pools()

    # Stop the SSRF hostname-resolution pool (no-op when no lookup ever ran).
    core_network.shutdown_ssrf_dns_executor()

    # Stop the durable-job worker, then release what the platform owns (the bus
    # consumer thread and any shared Redis clients) and unpublish it. That order
    # matters: the worker runs subscribers, and a subscriber that publishes needs
    # the bus still up.
    jasil_lifecycle.shutdown()

    # Clear the captured event loop; nothing may dispatch onto it after shutdown.
    core_async_bridge.set_main_loop(None)

    # Dispose the SQLAlchemy engine so all pooled
    # psycopg connections are closed deterministically.
    try:
        core_db_engine.dispose()
    except Exception as err:
        logger.error(
            "Error disposing database engine on shutdown",
            exc_info=err,
            extra=core_logger.context(console=True),
        )


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI) -> AsyncGenerator[None]:
    """Manage application startup and shutdown."""
    await startup_event(fastapi_app)
    bootstrap.drain_on_sigterm(fastapi_app.state.stopping, core_config.settings.resolved_shutdown_drain_seconds)
    proxy_refresh = asyncio.create_task(_keep_trusted_proxy_hostnames_resolved())
    try:
        yield
    finally:
        proxy_refresh.cancel()
        shutdown_event(fastapi_app)


def create_app() -> FastAPI:
    """Build, configure, and return the FastAPI app.

    Pre-flight: reject retired env vars, validate required
    env vars, ensure data directories exist, and configure
    the main logger so every subsequent log line is
    captured by the environment-appropriate handler.
    """
    # Pre-flight checks that must run before the app is
    # constructed: retired and required environment
    # variables and filesystem layout. Logger setup must
    # happen after config validation so log routing
    # reflects the validated settings.
    core_config.check_environment()
    core_logger.setup_main_logger()

    is_development = core_config.settings.ENVIRONMENT == "development"
    is_development_or_demo = core_config.settings.ENVIRONMENT in {"development", "demo"}

    # Define the FastAPI object
    fastapi_app = core_problem_details.ProblemDetailsFastAPI(
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        # The schema is served where the documentation pages are, and the published API reference holds it otherwise.
        openapi_url="/openapi.json" if is_development_or_demo else None,
        title="Endurain",
        summary="Endurain API for the Endurain app",
        servers=OPENAPI_SERVERS,
        openapi_tags=OPENAPI_TAGS,
        version=core_config.API_VERSION,
        license_info={
            "name": core_config.LICENSE_NAME,
            "identifier": core_config.LICENSE_IDENTIFIER,
            "url": core_config.LICENSE_URL,
        },
    )

    # FastAPI's documentation pages carry an inline script, so they are served by routes that allow it by hash.
    if is_development_or_demo:
        core_docs_pages.register_routes(fastapi_app, f"{core_config.ROOT_PATH}/docs", f"{core_config.ROOT_PATH}/redoc")

    # Set on SIGTERM; the readiness probe reads it.
    fastapi_app.state.stopping = threading.Event()

    # The security-headers middleware reads the CSP tile domains from app.state, so
    # seed the built-in providers here; startup replaces them with the configured list.
    fastapi_app.state.allowed_tile_domains = server_settings_constants.DEFAULT_ALLOWED_TILE_DOMAINS.copy()

    # Answer HEAD and default the caching rule of JSON. Added first, so it is the innermost middleware.
    fastapi_app.add_middleware(core_middleware.GetSemanticsMiddleware)

    # Store the outcome of a create that won an Idempotency-Key claim. Added right after the innermost layer, so it
    # sees the response as the route made it, and inside the layers that refuse a request before any route runs (they
    # never leave a claim); the replay itself is raised by a dependency and renders through every layer again.
    fastapi_app.add_middleware(core_idempotency.IdempotencyMiddleware)

    # Refuse a web request to a cookie route from an origin that is not allowed. Added first, so it sits inside CORS and
    # the security headers and its 403 carries both.
    fastapi_app.add_middleware(core_middleware.CookieRouteOriginMiddleware)

    # Refuse text PostgreSQL cannot store (a NUL character, a lone surrogate). Added before the body cap, so it sits
    # inside it and reads the body through the cap.
    fastapi_app.add_middleware(core_middleware_unstorable_text.UnstorableTextMiddleware)

    # Refuse an oversized body before anything reads it. Added before CORS, so the 413 still carries CORS headers.
    fastapi_app.add_middleware(core_middleware_body_limit.BodySizeLimitMiddleware)

    # Refuse the API while the stored data is upgraded to this release. Added before CORS, so the 503 carries CORS
    # headers and a request id, and outside the body cap, so a refused request's body is never read.
    fastapi_app.add_middleware(migrations_upgrade_middleware.UpgradeGateMiddleware)

    # Add CORS middleware to allow requests from the frontend
    if is_development:
        cors_allow_origins: list[str] = [
            "http://localhost:8080",
            "http://localhost:5173",
            "http://localhost:5174",
            core_config.settings.ENDURAIN_HOST,
        ]
    else:
        cors_allow_origins = [core_config.settings.ENDURAIN_HOST]

    # The websocket handshake is not covered by CORS, so its route checks the same list.
    fastapi_app.state.cors_allow_origins = cors_allow_origins
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_allow_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=list(core_middleware.CORS_ALLOW_HEADERS),
        expose_headers=list(core_middleware.CORS_EXPOSE_HEADERS),
        max_age=600,
    )

    # Add security headers middleware
    fastapi_app.add_middleware(core_middleware.SecurityHeadersMiddleware)

    # Add rate limiting
    fastapi_app.state.limiter = core_rate_limit.limiter
    core_exceptions.register_sync_handler(
        fastapi_app, core_rate_limit.RateLimitExceeded, core_rate_limit.rate_limit_exceeded_handler
    )
    core_exceptions.register_handler(
        fastapi_app,
        auth_dependencies.ClearRefreshTokenCookieError,
        auth_dependencies.clear_refresh_token_cookie_exception_handler,
    )
    # Single API boundary for the transport-agnostic domain errors raised by the
    # application layers (services, ingestion pipeline, file parsers). Those
    # layers do not import FastAPI to report a failure — this handler owns the
    # status code and renders the same ``{"detail": ...}`` body HTTPException
    # produces.
    core_exceptions.register_exception_handlers(fastapi_app)
    fastapi_app.add_middleware(core_rate_limit.RateLimitMiddleware)

    # Publishes the request so the audit context provider can read who is acting.
    fastapi_app.add_middleware(core_request_context.RequestContextMiddleware)

    # RequestIdMiddleware is added last so it executes
    # first in the request chain, ensuring every log
    # line (including those from other middlewares and
    # error responses) carries an X-Request-ID.
    fastapi_app.add_middleware(
        core_middleware_request_id.RequestIdMiddleware,
    )

    # Compression wraps everything above, so it is installed last: the API's JSON and the built
    # frontend bundle go out gzipped, with the headers every inner layer added.
    core_middleware.install_compression(fastapi_app)

    # Static mounts must be registered before the
    # catch-all frontend route included by api_router.
    # NOTE: activity thumbnails, activity media and user photos are intentionally
    # NOT mounted as public static files. Each is served by a token-gated route
    # (modules.activities.activity_thumbnail.public_router,
    # modules.activities.activity_media.public_router,
    # modules.users.users.photo_router), so a blob is only reachable with a valid
    # signed URL handed to a permitted viewer rather than at a guessable path.
    # Server images stay public: they are the login-page branding, needed before
    # anyone is authenticated.

    # Router files
    fastapi_app.include_router(api_router)

    return fastapi_app


# Create the FastAPI application
app = create_app()
