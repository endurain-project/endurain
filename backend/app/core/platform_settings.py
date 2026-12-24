"""Translate Endurain's settings into the substrate's configuration object.

JASIL never reads environment variables: the host builds a
:class:`~jasil.settings.JasilSettings` from whatever source it likes and installs
it once at startup. :data:`core.config.settings` stays the single place an
operator-facing variable is declared, documented, and validated; this module is
the one seam that maps those variables onto the substrate's shape.

The capability URIs come from ``core.config``'s ``substrate_*_uri`` properties
rather than its ``resolved_*`` ones. Those are the values the substrate is meant
to see — deliberately *not* folding in the ``local`` fallbacks, so a
``distributed`` or ``custom`` profile still presents an unset URI and JASIL still
refuses to guess one. ``core.config`` owns that distinction (and validates it in
``Settings._enforce_deployment_topology``) so the rule is stated once, next to
the variables it is about, instead of half here and half there.
"""

import jasil.profile as jasil_profile
import jasil.settings as jasil_settings

import core.config as core_config

#: The Redis Pub/Sub channel carrying realtime hints, namespaced to Endurain.
REALTIME_CHANNEL = "endurain:realtime"


def build_jasil_settings(
    settings: core_config.Settings,
    *,
    plain_areas: frozenset[str],
    isolation_preload: tuple[str, ...],
) -> jasil_settings.JasilSettings:
    """Build the substrate configuration from the application settings.

    Args:
        settings: The application settings to translate.
        plain_areas: Storage areas the local backend keeps as browsable
            ``{data_dir}/{area}/{key}`` files. The composition root supplies the
            areas the owning modules declare; S3 ignores them.
        isolation_preload: Modules the fork server of isolated calls imports once,
            so each child starts with them loaded. The composition root supplies
            the modules whose work runs isolated.

    Returns:
        The equivalent :class:`~jasil.settings.JasilSettings`.
    """
    return jasil_settings.JasilSettings(
        profile=jasil_profile.DeploymentProfile(settings.DEPLOYMENT_PROFILE.value),
        web_workers=settings.WEB_WORKERS,
        enforce_deployment_consistency=settings.ENVIRONMENT != "development",
        data_dir=settings.DATA_DIR,
        state_uri=settings.substrate_state_uri,
        storage_uri=settings.substrate_storage_uri,
        events_uri=settings.substrate_events_uri,
        lock_uri=settings.substrate_lock_uri,
        # Redis Pub/Sub channels are server-wide, so a deployment names its own.
        realtime_channel=REALTIME_CHANNEL,
        jobs=_build_job_settings(settings),
        job_worker_mode=settings.job_worker_mode,
        event_log=jasil_settings.EventLogSettings(enabled=settings.EVENT_LOG_ENABLED),
        # Every area uses the readable flat layout on local storage.
        storage=jasil_settings.StorageSettings(local_plain_areas=plain_areas),
        network=jasil_settings.NetworkSettings(ssrf_allowed_hosts=tuple(settings.SSRF_ALLOWED_HOSTS)),
        audit=_build_audit_settings(settings),
        # The URI stays unset: ``process://`` in every profile.
        isolation=jasil_settings.IsolationSettings(preload=isolation_preload),
    )


def _build_audit_settings(settings: core_config.Settings) -> jasil_settings.AuditSettings:
    """Map the audit-trail variables onto ``AuditSettings``.

    The signing key is a secret, so it is read through ``read_secret`` (and its ``_FILE`` variant) rather than
    kept on ``Settings``. Retention and legal hold are server settings, read at each maintenance run through the
    source ``module_registry.configure_audit`` installs.
    """
    return jasil_settings.AuditSettings(
        signing_key=core_config.read_secret("AUDIT_SIGNING_KEY") or None,
        external_sink_uri=settings.AUDIT_EXTERNAL_SINK_URI or None,
        app_name="endurain",
        app_version=core_config.API_VERSION,
    )


def _build_job_settings(settings: core_config.Settings) -> jasil_settings.JobSettings:
    """Map the durable-job variables onto ``JobSettings``.

    The retention of the job history, like that of the event log, is a server setting, read at each prune through the
    source ``module_registry.configure_application`` installs.
    """
    return jasil_settings.JobSettings(
        enabled=settings.JOBS_ENABLED,
        lease_seconds=settings.JOBS_LEASE_SECONDS,
        batch_size=settings.JOBS_BATCH_SIZE,
        backoff_base_seconds=settings.JOBS_BACKOFF_BASE_SECONDS,
        backoff_max_seconds=settings.JOBS_BACKOFF_MAX_SECONDS,
        poll_interval_seconds=settings.JOBS_POLL_INTERVAL_SECONDS,
        max_attempts=settings.JOBS_MAX_ATTEMPTS,
    )
