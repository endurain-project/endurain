"""Builds the admin view of the deployment configuration from the settings the process started with."""

import jasil.settings as jasil_settings

import core.config as core_config
import modules.server_settings.deployment_schema as deployment_schema

#: The kind of backend each URI scheme selects. The rest of the URI may hold a host or a password and is never read.
_KIND_BY_SCHEME: dict[str, deployment_schema.BackendKind] = {
    "memory": deployment_schema.BackendKind.MEMORY,
    "redis": deployment_schema.BackendKind.REDIS,
    "rediss": deployment_schema.BackendKind.REDIS,
    "unix": deployment_schema.BackendKind.REDIS,
    "local": deployment_schema.BackendKind.LOCAL,
    "s3": deployment_schema.BackendKind.S3,
    "file": deployment_schema.BackendKind.FILE,
    "noop": deployment_schema.BackendKind.NOOP,
    "postgres-advisory": deployment_schema.BackendKind.POSTGRES_ADVISORY,
    "none": deployment_schema.BackendKind.NONE,
}


def _kind(uri: str) -> deployment_schema.BackendKind:
    """Return the kind of backend a capability URI selects."""
    return _KIND_BY_SCHEME[uri.partition("://")[0]]


def _backend(resolved_uri: str, *configured: str | None) -> deployment_schema.BackendRead:
    """Describe a backend by the URI in use and the settings that could have named it."""
    return deployment_schema.BackendRead(kind=_kind(resolved_uri), is_set=any(configured))


def get_deployment(
    settings: core_config.Settings, audit: jasil_settings.AuditSettings
) -> deployment_schema.DeploymentRead:
    """Return the deployment configuration an administrator may read.

    Args:
        settings: The application settings.
        audit: The audit settings the platform runs with. They hold the signing key, which is not on ``settings``.

    Returns:
        The configuration, without any secret or connection address.
    """
    return deployment_schema.DeploymentRead(
        profile=settings.DEPLOYMENT_PROFILE,
        web_workers=settings.WEB_WORKERS,
        public_address=settings.ENDURAIN_HOST,
        timezone=settings.TZ,
        log_level=settings.LOG_LEVEL,
        jobs=deployment_schema.DeploymentJobsRead(
            enabled=settings.JOBS_ENABLED,
            in_process_worker=settings.JOBS_RUN_IN_PROCESS_WORKER,
            queues=None if settings.JOBS_QUEUES is None else list(settings.JOBS_QUEUES),
            max_attempts=settings.JOBS_MAX_ATTEMPTS,
            backoff_base_seconds=settings.JOBS_BACKOFF_BASE_SECONDS,
            backoff_max_seconds=settings.JOBS_BACKOFF_MAX_SECONDS,
            lease_seconds=settings.JOBS_LEASE_SECONDS,
            batch_size=settings.JOBS_BATCH_SIZE,
            poll_interval_seconds=settings.JOBS_POLL_INTERVAL_SECONDS,
        ),
        network=deployment_schema.DeploymentNetworkRead(
            trusted_proxies=settings.TRUSTED_PROXIES,
            allowed_redirect_uris=sorted(settings.ALLOWED_REDIRECT_URIS),
            ssrf_allowed_hosts=settings.SSRF_ALLOWED_HOSTS,
            csp_additional_connect_src=settings.CSP_ADDITIONAL_CONNECT_SRC,
            hsts_preload=settings.HSTS_PRELOAD,
            rate_limit_enabled=settings.RATE_LIMIT_ENABLED,
            api_key_query_param_allowed=settings.ALLOW_API_KEY_QUERY_PARAM,
        ),
        backends=deployment_schema.DeploymentBackendsRead(
            state=_backend(settings.resolved_state_uri, settings.STATE_URI, settings.REDIS_URL),
            events=_backend(settings.resolved_events_uri, settings.EVENTS_URI, settings.REDIS_URL),
            storage=_backend(settings.resolved_storage_uri, settings.STORAGE_URI),
            lock=_backend(settings.resolved_lock_uri, settings.LOCK_URI),
        ),
        audit=deployment_schema.DeploymentAuditRead(
            checkpoints_signed=audit.signing_key is not None,
            external_copy=None if audit.external_sink_uri is None else _kind(audit.external_sink_uri),
        ),
    )
