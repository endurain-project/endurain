"""Application configuration.

Environment-driven values are loaded into a single
:class:`Settings` instance backed by ``pydantic-settings``.
This gives us typed access, declarative validation,
``.env`` file support, and a single override point for
tests.

Module-level constants are kept (``LOG_LEVEL``,
``ENDURAIN_HOST``, ``DATA_DIR``, …) as thin aliases to
``settings.X`` so that existing call sites
(``core_config.LOG_LEVEL``, etc.) and existing test
mocks (``mock.patch("...core_config.ATTR")``) keep
working unchanged.
"""

import ipaddress
import json
import os
import stat
import uuid
from collections.abc import Iterable
from pathlib import Path
from tempfile import gettempdir
from typing import Annotated, Self
from urllib.parse import urlsplit

import jasil.capabilities as platform_capabilities
import jasil.profile as platform_profile
from cryptography.fernet import Fernet
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

import core.backend_uris as core_backend_uris
import core.environment as core_environment
import core.job_queues as core_job_queues
import core.logger as core_logger
import core.network as core_network
import core.portal_links as core_portal_links
import core.redirect_schemes as core_redirect_schemes

logger = core_logger.get_logger(__name__)

# Pure constants — neither env-driven nor derived from settings.
API_VERSION = "v2027.1.0-beta1"
#: The release's year and month, ``2027.1`` for ``v2027.1.0-beta1``: what a profile archive's format follows.
API_RELEASE = ".".join(API_VERSION.removeprefix("v").split(".")[:2])
LICENSE_NAME = "GNU Affero General Public License v3.0 or later"
LICENSE_IDENTIFIER = "AGPL-3.0-or-later"
LICENSE_URL = "https://spdx.org/licenses/AGPL-3.0-or-later.html"
ROOT_PATH = "/api/v1"

#: The shortest ``SECRET_KEY`` accepted; ``openssl rand -hex 32``, which the docs prescribe, gives 64.
MIN_SECRET_KEY_LENGTH = 32

#: The fewest distinct characters a ``SECRET_KEY`` may use; ``openssl rand -hex 32`` always clears it (16 symbols).
MIN_SECRET_KEY_DISTINCT_CHARACTERS = 10

# Secrets published in ``.env.example``. A deployment that keeps one runs with a value anyone can read, so startup
# refuses it. Each maps to the command that generates a replacement.
PUBLISHED_EXAMPLE_SECRETS: dict[str, tuple[frozenset[str], str]] = {
    "SECRET_KEY": (
        frozenset({"69b85208190c96821050d4ba980a8a95d928ab7e0ebf1a40b8ef6d09fd8367d3"}),
        "openssl rand -hex 32",
    ),
    "FERNET_KEY": (
        frozenset({"7NfMMRSCWcoNDSjqBX8WoYH9nTFk1VdQOdZY13po53Y="}),
        "openssl rand -base64 32 | tr '+/' '-_'",
    ),
    "DB_PASSWORD": (
        frozenset({"aee5c0d342f5a88dfe657bff3d21ddb31643cdbedd21177e20ec8524b15e3648"}),
        "openssl rand -hex 32",
    ),
}


SERVER_IMAGES_URL_PATH = "server_images"

SUPPORTED_FILE_FORMATS = [
    ".fit",
    ".gpx",
    ".tcx",
    ".gz",
]  # used to screen bulk import files


#: What a deployment needs before a process other than the API may run the scheduler.
DEDICATED_SCHEDULER_REQUIREMENT = (
    "JOBS_ENABLED=true and a deployment of several processes with shared state (JOBS_RUN_IN_PROCESS_WORKER=false, "
    "WEB_WORKERS above 1 or DEPLOYMENT_PROFILE=distributed); a single container runs the scheduler in the API"
)


# Settings — every value driven by an environment variable.
class Settings(BaseSettings):
    """Environment-driven configuration values.

    Field names mirror their environment variable names
    so the existing ``ENDURAIN_HOST``, ``LOG_LEVEL``, …
    contract is preserved end-to-end.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        # A refused value may be an address with a password, and the error ends up in logs.
        hide_input_in_errors=True,
    )

    # --- Logging / environment ---
    LOG_LEVEL: str = "info"
    # Websocket PING/PONG keepalive frames are logged at DEBUG; hidden unless enabled.
    LOG_WEBSOCKET_FRAMES: bool = False
    ENVIRONMENT: core_environment.Environment = "production"
    TZ: str = "UTC"

    # --- Deployment shape ---
    # DEPLOYMENT_PROFILE shapes every infrastructure capability
    # (state, storage, events, coordination lock):
    #   local       - single process/node; in-memory state, local disk (default)
    #   distributed - multi-node; requires shared state (Redis) + object storage
    #   custom      - no profile defaults; every capability set explicitly
    # WEB_WORKERS is the number of web-server worker processes; when it is > 1
    # the deployment needs shared state even under the local profile.
    DEPLOYMENT_PROFILE: platform_profile.DeploymentProfile = platform_profile.DeploymentProfile.LOCAL
    WEB_WORKERS: int = 1
    # Whether the API brings the schema and the data to this release when it starts. Turn off when a migration step
    # (APP_ROLE=migrate) does it before a rollout: the API then waits for the current schema, as a worker does.
    MIGRATE_ON_STARTUP: bool = True
    # Whether the API runs the scheduler: the recurring jobs, the outbox relay, the lease reaper and the startup tasks.
    # Turn off when a process of its own (APP_ROLE=scheduler) runs them, so their load does not grow with the replicas.
    SCHEDULER_ENABLED: bool = True
    # How long the API keeps serving after SIGTERM while its readiness probe fails, so a load balancer stops sending it
    # requests first. Unset, it depends on the profile (``resolved_shutdown_drain_seconds``).
    SHUTDOWN_DRAIN_SECONDS: int | None = Field(default=None, ge=0)
    # Where a worker or a scheduler, which has no web server, answers its liveness and readiness probes.
    HEALTH_PORT: int = Field(default=8081, ge=1, le=65535)
    # Sync-route concurrency. Every activities/followers route is now a sync
    # ``def`` handler, so FastAPI runs it in Starlette's shared anyio worker
    # threadpool (default ~40 tokens per process). That thread count — not the event
    # loop — bounds how many requests can do blocking DB work at once, so the
    # practical per-process ceiling under sustained load is roughly the smaller of
    # the ~40 anyio threads and the SQLAlchemy pool (60 = pool_size 20 + overflow 40,
    # see core/database.py). Recommendation: the ~40 default threads sit safely under
    # that 60-connection pool, so leave both as-is for typical self-host use, and
    # scale out with WEB_WORKERS (each worker gets its own threadpool + pool) rather
    # than inflating a single threadpool. If you raise the anyio token count
    # (``anyio.to_thread.current_default_thread_limiter().total_tokens`` at startup),
    # raise the DB pool to match — extra threads contending for the same 60
    # connections just trade event-loop blocking for pool-checkout latency. Monitor
    # DB pool-checkout wait time and threadpool saturation before tuning either.

    # --- Host / redirects ---
    ENDURAIN_HOST: str = "http://localhost:8080"
    # NoDecode disables the default JSON pre-parsing for
    # complex types so the validators below see the raw
    # comma-separated env value (e.g. "a,b,c") rather than
    # JSON. Without this pydantic-settings would attempt
    # ``json.loads`` first and raise on plain strings.
    # Exact redirect addresses native apps may use (custom-scheme or claimed-https); any other redirect that carries a
    # scheme is refused. The default is the Endurain mobile app's callback, its applicationId in reverse-DNS form
    # (RFC 8252 7.1).
    ALLOWED_REDIRECT_URIS: Annotated[set[str], NoDecode] = {"com.endurain.endurain:/auth/sso/callback"}
    TRUSTED_PROXIES: Annotated[list[str], NoDecode] = []
    # Narrow SSRF exception list for admin-configured
    # outbound calls (currently OIDC discovery / JWKS).
    # Accepts exact hostnames (case-insensitive) and
    # explicit IPv4/IPv6 CIDRs. Wildcards and overly
    # broad ranges (IPv4 prefix < 8, IPv6 prefix < 32)
    # are ignored with a startup warning to prevent
    # accidental neutering of the SSRF guard.
    SSRF_ALLOWED_HOSTS: Annotated[list[str], NoDecode] = []
    # Extra origins appended to the Content-Security-Policy
    # ``connect-src`` directive. Needed when Endurain runs
    # behind a forward-auth reverse proxy (e.g. Pangolin)
    # that redirects API calls to its own domain for session
    # validation; without its origin here the browser blocks
    # the redirect. Comma-separated CSP source expressions
    # (e.g. "https://auth.example.com"). Overly broad values
    # (bare "*", scheme-only "https:") are dropped at startup
    # because they would defeat the connect-src protection.
    CSP_ADDITIONAL_CONNECT_SRC: Annotated[list[str], NoDecode] = []
    # Adds ``preload`` to the Strict-Transport-Security header sent in
    # deployed environments. It only matters once the operator submits the
    # domain to hstspreload.org, and removal from the list is slow.
    HSTS_PRELOAD: bool = False

    # --- External account links ---
    # A JSON list of links every user sees in their settings, such as a billing portal:
    # [{"url": "/billing/", "label": "Manage account", "translations": {"de": "Konto verwalten"}}].
    # Shown only under the distributed profile (``resolved_account_portal_links``).
    ACCOUNT_PORTAL_LINKS: Annotated[list[core_portal_links.AccountPortalLink], NoDecode] = []
    # The address of the hosting provider's admin console, ``https://`` or a same-origin path such as ``/admin/``.
    # Only administrators read it, and only under the distributed profile (``resolved_admin_console_url``).
    ADMIN_CONSOLE_URL: str | None = None

    # --- Internal caches (populated at startup) ---
    # Hostnames from TRUSTED_PROXIES, resolved to IPs at startup and cached.
    # Used by _is_trusted_peer() to check resolved hostname IPs.
    _resolved_trusted_proxy_ips: set[str] = set()

    # Whether the API also serves the built frontend from FRONTEND_DIR. Turn off when the endurain-web image, a web
    # server or a CDN serves it on the same address; the API then answers 404 for every path that is not its own.
    SERVE_FRONTEND: bool = True

    # --- Filesystem layout ---
    # Activity media and thumbnails are deliberately absent: they are blobs
    # addressed through the platform StorageProvider, whose local backend owns
    # the ``{DATA_DIR}/{area}`` layout. A settable directory here would be a
    # second source of truth for the same path, and meaningless on object storage.
    FRONTEND_DIR: str = "/app/frontend/dist"
    BACKEND_DIR: str = "/app/backend"
    DATA_DIR: str = ""
    LOGS_DIR: str = ""
    FILES_DIR: str = ""

    # --- Rate limiting ---
    RATE_LIMIT_ENABLED: bool = True

    # --- Shared ephemeral state ---
    # One backend for rate-limit counters, auth lockout, pending-MFA, MFA
    # setup secrets, Garmin MFA codes, and websocket tickets. Selected by
    # DEPLOYMENT_PROFILE with this precedence (highest wins):
    #   STATE_URI (explicit) -> REDIS_URL (shared Redis) -> memory:// (the
    #   local-profile default). A distributed or multi-worker deployment that
    #   resolves to memory:// is rejected at startup.
    STATE_URI: str | None = None
    # Shared Redis DSN; the default for every Redis-backed capability with no
    # explicit per-capability URI.
    REDIS_URL: str | None = None

    # --- Blob storage (activity thumbnails, media, images) ---
    # local:// (default) stores each area as a subdirectory under DATA_DIR;
    # s3://bucket/prefix uses S3-compatible object storage (install the `s3` extra
    # for boto3). The scheme selects the StorageProvider backend independently of
    # DEPLOYMENT_PROFILE.
    STORAGE_URI: str | None = None

    # --- Event bus (pub/sub) ---
    # memory:// (default) dispatches subscribers in-process synchronously;
    # redis://… uses Redis Streams with a consumer group. Precedence:
    # EVENTS_URI -> REDIS_URL -> memory:// (the local-profile default).
    EVENTS_URI: str | None = None

    # --- Event observability (event_log table) ---
    # When enabled (default), the event bus records every event's lifecycle
    # (published -> processing -> completed/failed) to the ``event_log`` table so
    # it can be queried for diagnostics. Disable to skip the
    # per-event database writes if the extra import-path latency ever matters.
    EVENT_LOG_ENABLED: bool = True

    # --- Audit trail (jasil_audit_log) ---
    # Append-only record of security-relevant actions, written in the same
    # transaction as the change it describes. The trail is kept for the
    # platform's default retention (90 days) with no legal hold.
    # Optional write-once copy of every audit checkpoint, kept outside the
    # database: file:///absolute/directory or s3://bucket/prefix. The signing
    # key (AUDIT_SIGNING_KEY) is a secret and read separately via ``read_secret``.
    AUDIT_EXTERNAL_SINK_URI: str | None = None

    # --- Coordination lock (scheduler/backfill single-runner) ---
    # noop:// always acquires (single process); postgres-advisory:// uses
    # pg_try_advisory_lock on the main database so only one replica runs a
    # scheduled job. Precedence: LOCK_URI -> profile default (noop:// locally,
    # postgres-advisory:// for the distributed profile).
    LOCK_URI: str | None = None

    # --- Durable job queue (processing_jobs + outbox) ---
    # When enabled, derived work (thumbnails and future computations) reacting to
    # a domain event is staged in the ``event_outbox``, relayed into per-subscriber
    # ``processing_jobs`` rows, and run by a worker with retry/backoff and a
    # dead-letter terminal state — so a failed or crashed handler is retried
    # instead of silently lost. Delivery is best-effort at the publish seam (the
    # outbox write is not atomic with the per-CRUD domain commit), so every
    # subscriber must also have a reconciliation net. Disabled by default: derived
    # work then dispatches inline through the event bus (the local-profile
    # behaviour). PostgreSQL is the source of truth in both cases.
    JOBS_ENABLED: bool = False
    # Attempt ceiling before a job is dead-lettered.
    JOBS_MAX_ATTEMPTS: int = 5
    # Exponential backoff between retries: base delay and ceiling (seconds).
    JOBS_BACKOFF_BASE_SECONDS: int = 5
    JOBS_BACKOFF_MAX_SECONDS: int = 3600
    # How long a claimed job's lease lasts before the reaper requeues it (seconds).
    JOBS_LEASE_SECONDS: int = 300
    # Maximum jobs a worker claims (and outbox rows the relay drains) per pass.
    JOBS_BATCH_SIZE: int = 10
    # Idle wait between empty worker polls (seconds).
    JOBS_POLL_INTERVAL_SECONDS: float = 2.0
    # Whether the API process also runs an in-process job worker. Keep on for
    # single-node deployments; turn off when running dedicated worker processes
    # (APP_ROLE=worker) so the API only publishes and schedules maintenance.
    JOBS_RUN_IN_PROCESS_WORKER: bool = True
    # The queues a dedicated worker (APP_ROLE=worker) serves, comma-separated (``default``, ``background``,
    # ``enrichment``); unset, it serves them all. A worker per queue keeps the work a user
    # waits on from queueing behind thumbnails, geocoding, imports and exports (``core.job_queues``).
    JOBS_QUEUES: Annotated[tuple[str, ...] | None, NoDecode] = None

    # --- API key delivery ---
    # Allow API keys to be passed as a ``?api_key=`` query parameter.
    # Disabled by default because query-string credentials appear in
    # access logs, proxy histories, and browser history.
    # Enable only if you have integrations that cannot set custom headers.
    ALLOW_API_KEY_QUERY_PARAM: bool = False

    # ----- Validators -----

    @field_validator("LOG_LEVEL", "ENVIRONMENT", mode="before")
    @classmethod
    def _to_lower(cls, v: str) -> str:
        return v.lower() if isinstance(v, str) else v

    @field_validator("DEPLOYMENT_PROFILE", mode="before")
    @classmethod
    def _parse_deployment_profile(
        cls, v: str | platform_profile.DeploymentProfile | None
    ) -> platform_profile.DeploymentProfile:
        """Normalise DEPLOYMENT_PROFILE to a DeploymentProfile (raises on typo)."""
        return platform_profile.parse_profile(v)

    @field_validator("WEB_WORKERS", mode="before")
    @classmethod
    def _parse_web_workers(cls, v: str | int | None) -> int:
        """Coerce WEB_WORKERS to an int >= 1, tolerating blank/invalid input."""
        if v is None or v == "":
            return 1
        try:
            parsed = int(v)
        except TypeError, ValueError:
            logger.warning(
                "Invalid WEB_WORKERS value, expected a positive integer; defaulting to 1",
                extra=core_logger.context(console=True),
            )
            return 1
        return parsed if parsed >= 1 else 1

    @field_validator("ENDURAIN_HOST")
    @classmethod
    def _validate_endurain_host(cls, v: str) -> str:
        """Require the public address to be an origin: ``http(s)://host[:port]``, and return it in canonical form.

        The canonical form is the one a browser sends as ``Origin`` (RFC 6454): lower-case scheme and host, the default
        port of the scheme dropped. It is the token ``iss`` and ``aud`` and the CORS and websocket origin.

        Returns:
            The origin with a lower-case scheme and host and no default port.

        Raises:
            ValueError: If the value has no scheme or host, a scheme other than http or https, user info, a path
                (a trailing slash included), a query or a fragment, or an invalid port.
        """
        message = f"ENDURAIN_HOST '{v}' must look like https://host[:port], with no user info, path, query or fragment"
        if any(char.isspace() or char in "\\?#@" for char in v):
            raise ValueError(message)
        try:
            parts = urlsplit(v)
            _ = parts.port
        except ValueError as err:
            raise ValueError(message) from err
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.path:
            raise ValueError(message)
        host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
        default_port = 443 if parts.scheme == "https" else 80
        port = parts.port
        return f"{parts.scheme}://{host}" if port is None or port == default_port else f"{parts.scheme}://{host}:{port}"

    @field_validator("ALLOWED_REDIRECT_URIS", mode="before")
    @classmethod
    def _parse_allowed_redirect_uris(cls, v: str | Iterable[object] | None) -> set[str]:
        """Accept comma-separated env value or already-parsed iterable.

        Each entry is a ``scheme:target`` address, the ``//`` optional (RFC 3986); its scheme is lower-cased and the
        rest is kept as written. An ``https`` entry must be ``https://host/...`` with a host, no userinfo and a valid
        port.

        Raises:
            ValueError: If an entry has a control character, is not ``scheme:target``, has an unsafe scheme
                (``core.redirect_schemes``), or is a malformed ``https`` address.
        """
        if v is None or v == "":
            return set()
        entries = v.split(",") if isinstance(v, str) else [str(entry) for entry in v]
        uris: set[str] = set()
        for entry in (e.strip() for e in entries):
            if not entry:
                continue
            if any(ord(char) < 0x20 or ord(char) == 0x7F for char in entry):
                raise ValueError("ALLOWED_REDIRECT_URIS must not contain control characters")
            scheme = core_redirect_schemes.uri_scheme(entry)
            if scheme is None or not entry[len(scheme) + 1 :].removeprefix("//"):
                raise ValueError(f"ALLOWED_REDIRECT_URIS entry '{entry}' must look like scheme:target")
            if scheme in core_redirect_schemes.UNSAFE_REDIRECT_SCHEMES:
                raise ValueError(f"ALLOWED_REDIRECT_URIS must not contain unsafe schemes: {scheme}")
            address = core_redirect_schemes.normalise_redirect_uri(entry)
            if scheme == "https" and not core_redirect_schemes.is_https_address_with_host(address):
                raise ValueError(
                    f"ALLOWED_REDIRECT_URIS https entry '{entry}' must look like https://host/path, "
                    "with a host, no user info and a valid port"
                )
            uris.add(address)
        return uris

    @field_validator("ACCOUNT_PORTAL_LINKS", mode="before")
    @classmethod
    def _parse_account_portal_links(cls, v: object) -> object:
        """Read the env value as JSON; blank means no link.

        Raises:
            ValueError: If the text is not JSON.
        """
        if not isinstance(v, str):
            return v
        if not v.strip():
            return []
        try:
            return json.loads(v)
        except json.JSONDecodeError as err:
            raise ValueError(f"ACCOUNT_PORTAL_LINKS must be a JSON list: {err.msg} at position {err.pos}") from err

    @field_validator("ADMIN_CONSOLE_URL")
    @classmethod
    def _validate_admin_console_url(cls, v: str | None) -> str | None:
        """Read blank as unset and apply the address rule of an operator's link.

        Raises:
            ValueError: If the address is neither ``https://host/...`` nor a same-origin path.
        """
        if v is None or not v.strip():
            return None
        return core_portal_links.require_link_address(v.strip())

    @field_validator("JOBS_QUEUES", mode="before")
    @classmethod
    def _parse_job_queues(cls, v: str | Iterable[str] | None) -> tuple[str, ...] | None:
        """Accept a comma-separated env value or an iterable; each queue once, in order; empty means every queue.

        Raises:
            ValueError: If a name is not a queue a subscriber is registered on.
        """
        if v is None:
            return None
        entries = v.split(",") if isinstance(v, str) else [str(entry) for entry in v]
        queues = tuple(dict.fromkeys(entry.strip() for entry in entries if entry.strip()))
        unknown = [queue for queue in queues if queue not in core_job_queues.ALL]
        if unknown:
            raise ValueError(
                f"JOBS_QUEUES names unknown queues {unknown}; the queues are {', '.join(core_job_queues.ALL)}"
            )
        return queues or None

    @model_validator(mode="after")
    def _require_a_dedicated_worker_for_job_queues(self) -> Self:
        """Refuse ``JOBS_QUEUES`` where no dedicated worker reads it.

        The API's in-process worker serves every queue, so the setting would silently do nothing there.

        Raises:
            ValueError: If ``JOBS_QUEUES`` is set while the API runs the in-process worker.
        """
        if self.JOBS_QUEUES is not None and self.job_worker_mode is platform_profile.JobWorkerMode.IN_PROCESS:
            raise ValueError(
                "JOBS_QUEUES selects the queues of a dedicated worker: set JOBS_ENABLED=true and "
                "JOBS_RUN_IN_PROCESS_WORKER=false, and run the worker with APP_ROLE=worker"
            )
        return self

    @property
    def supports_dedicated_scheduler(self) -> bool:
        """Whether a process other than the API may run the scheduler.

        It needs durable jobs: without them the API's own pools run the work, and another process would take what they
        hold for work lost in a restart. It also needs the shared state and lock only a deployment of several
        processes is held to.
        """
        return self.JOBS_ENABLED and self.resolved_deployment_topology.multi_process

    @model_validator(mode="after")
    def _require_a_deployment_that_can_split_the_scheduler(self) -> Self:
        """Refuse ``SCHEDULER_ENABLED=false`` where no other process could run the scheduler.

        Raises:
            ValueError: If the API leaves the scheduler out of a deployment without durable jobs or shared state.
        """
        if not self.SCHEDULER_ENABLED and not self.supports_dedicated_scheduler:
            raise ValueError(f"SCHEDULER_ENABLED=false requires {DEDICATED_SCHEDULER_REQUIREMENT}")
        return self

    @field_validator("TRUSTED_PROXIES", mode="before")
    @classmethod
    def _parse_trusted_proxies(cls, v: str | list[str] | None) -> list[str]:
        """Accept comma-separated env value or already-parsed iterable."""
        if v is None or v == "":
            return []
        if isinstance(v, str):
            return [ip.strip() for ip in v.split(",") if ip.strip()]
        return v

    @field_validator("TRUSTED_PROXIES", mode="after")
    @classmethod
    def _validate_trusted_proxies(cls, v: list[str]) -> list[str]:
        """Validate TRUSTED_PROXIES entries are valid IPs, CIDRs, hostnames, or '*'.

        Entries may be:
        - Exact IPs (IPv4 or IPv6)
        - CIDR ranges (e.g., 10.0.0.0/8)
        - Hostnames (e.g., proxy.internal, caddy)
        - Wildcard '*' (trusts all peers)

        Invalid entries are rejected with a ValidationError.
        Hostnames are not resolved at config validation time;
        resolution happens at startup in Phase 2.
        """
        for entry in v:
            entry = entry.strip()
            if not entry:
                continue

            # Wildcard is allowed
            if entry == "*":
                continue

            # Try to parse as IP or CIDR
            if core_network._looks_like_ip(entry) or "/" in entry:
                try:
                    ipaddress.ip_network(entry, strict=False)
                    continue
                except ValueError as err:
                    raise ValueError(
                        f"Invalid TRUSTED_PROXIES entry '{entry}': not a valid IP address or CIDR range."
                    ) from err

            # Hostname: validate RFC 1123 syntax before accepting.
            else:
                if not core_network._is_valid_hostname(entry):
                    raise ValueError(f"Invalid TRUSTED_PROXIES entry '{entry}': not a valid hostname.")

        return v

    @field_validator("CSP_ADDITIONAL_CONNECT_SRC", mode="before")
    @classmethod
    def _parse_csp_additional_connect_src(cls, v: str | Iterable[object] | None) -> list[str]:
        """Parse the extra CSP ``connect-src`` origins.

        Accepts a comma-separated env value or an already
        parsed iterable. Entries are dropped with a warning
        (rather than failing startup) when they are unsafe:

        - Containing whitespace or ``;`` would let a value
          break out of the directive (header injection).
        - The bare wildcard ``*`` would allow connections to
          any origin and defeats the connect-src control. Host
          wildcards like ``https://*.example.com`` are kept.
        - Scheme-only sources (``https:``, ``ws:``, ...) allow
          any host on that scheme and are similarly too broad.
        """
        if v is None or v == "":
            return []
        raw_entries = [e.strip() for e in v.split(",")] if isinstance(v, str) else [str(e).strip() for e in v]

        cleaned: list[str] = []
        for entry in raw_entries:
            if not entry:
                continue
            if ";" in entry or any(c.isspace() for c in entry):
                logger.warning(
                    f"Ignoring invalid CSP_ADDITIONAL_CONNECT_SRC entry '{entry}': must not contain whitespace or ';'.",
                    extra=core_logger.context(console=True),
                )
                continue
            if entry == "*":
                logger.warning(
                    "Ignoring wildcard '*' in CSP_ADDITIONAL_CONNECT_SRC: it would allow "
                    "connections to any origin and defeats the connect-src protection.",
                    extra=core_logger.context(console=True),
                )
                continue
            # Scheme-only sources (e.g. "https:", "ws:") end in ':' with no host
            # and allow any host on that scheme — too broad for an allowlist.
            if entry.endswith(":") and "/" not in entry:
                logger.warning(
                    f"Ignoring scheme-only CSP_ADDITIONAL_CONNECT_SRC entry '{entry}': "
                    "it allows any host on that scheme and is too broad for connect-src.",
                    extra=core_logger.context(console=True),
                )
                continue
            cleaned.append(entry)
        return cleaned

    @field_validator("SSRF_ALLOWED_HOSTS", mode="before")
    @classmethod
    def _parse_ssrf_allowed_hosts(cls, v: str | Iterable[object] | None) -> list[str]:
        """Parse and validate the SSRF allowlist.

        Accepts a comma-separated env value or an already
        parsed iterable. Entries may be:

        - Exact hostnames (e.g. ``auth.example.com``).
          Lower-cased and stripped of any URL scheme,
          path, or port (only the host label is kept).
        - Explicit CIDRs (e.g. ``10.10.0.0/24`` or
          ``fd00::/64``). The prefix length must be
          tight enough to be auditable: IPv4 ``>= 8``
          and IPv6 ``>= 32``.

        Rejects:

        - Wildcards (``*`` or empty entries).
        - ``0.0.0.0/0`` / ``::/0`` and any range broader
          than the limits above.

        Invalid entries are dropped with a warning so a
        single typo does not block startup, but at least
        one valid entry must remain for the field to
        take effect.
        """
        if v is None or v == "":
            return []
        raw_entries = [e.strip() for e in v.split(",")] if isinstance(v, str) else [str(e).strip() for e in v]

        cleaned: list[str] = []
        for entry in raw_entries:
            if not entry or entry == "*":
                if entry == "*":
                    logger.warning(
                        "Ignoring wildcard '*' entry in SSRF_ALLOWED_HOSTS (not permitted).",
                        extra=core_logger.context(console=True),
                    )
                continue

            # CIDR / IP entry
            if "/" in entry or core_network._looks_like_ip(entry):
                try:
                    network = ipaddress.ip_network(entry, strict=False)
                except ValueError:
                    logger.warning(
                        f"Ignoring invalid SSRF_ALLOWED_HOSTS entry '{entry}': not a valid IP or CIDR.",
                        extra=core_logger.context(console=True),
                    )
                    continue
                min_prefix = 8 if network.version == 4 else 32
                if network.prefixlen < min_prefix:
                    logger.warning(
                        f"Ignoring overly broad SSRF_ALLOWED_HOSTS "
                        f"entry '{entry}': prefix /{network.prefixlen} "
                        f"is wider than the minimum /{min_prefix} for "
                        f"IPv{network.version}.",
                        extra=core_logger.context(console=True),
                    )
                    continue
                cleaned.append(str(network))
                continue

            # Hostname entry — strip scheme/port/path
            host = entry.lower()
            if "://" in host:
                host = host.split("://", 1)[1]
            host = host.split("/", 1)[0]
            if host.startswith("["):  # IPv6 literal w/ optional :port
                bracket = host.find("]")
                if bracket != -1:
                    host = host[1:bracket]
            elif ":" in host and host.count(":") == 1:
                host = host.split(":", 1)[0]
            if not host:
                logger.warning(
                    f"Ignoring empty SSRF_ALLOWED_HOSTS hostname from entry '{entry}'.",
                    extra=core_logger.context(console=True),
                )
                continue
            cleaned.append(host)

        return cleaned

    @model_validator(mode="after")
    def _fill_filesystem_defaults(self) -> Self:
        """Derive directory defaults from BACKEND_DIR when not explicit."""
        if not self.DATA_DIR:
            self.DATA_DIR = f"{self.BACKEND_DIR}/data"
        if not self.LOGS_DIR:
            self.LOGS_DIR = f"{self.BACKEND_DIR}/logs"
        if not self.FILES_DIR:
            self.FILES_DIR = f"{self.DATA_DIR}/activity_files"
        return self

    @property
    def _shows_operator_links(self) -> bool:
        """Whether the operator's links are shown: only under the ``distributed`` profile."""
        return self.DEPLOYMENT_PROFILE is platform_profile.DeploymentProfile.DISTRIBUTED

    @property
    def resolved_account_portal_links(self) -> list[core_portal_links.AccountPortalLink]:
        """The account links to show: ``ACCOUNT_PORTAL_LINKS`` under the ``distributed`` profile, else none."""
        return self.ACCOUNT_PORTAL_LINKS if self._shows_operator_links else []

    @property
    def resolved_admin_console_url(self) -> str | None:
        """The admin console link to show: ``ADMIN_CONSOLE_URL`` under the ``distributed`` profile, else None."""
        return self.ADMIN_CONSOLE_URL if self._shows_operator_links else None

    @property
    def resolved_state_uri(self) -> str:
        """Effective storage URI for all shared ephemeral state.

        One profile-driven backend for rate-limit counters, auth lockout,
        pending-MFA, MFA setup secrets, Garmin MFA codes, and websocket
        tickets. Precedence: ``STATE_URI`` -> ``REDIS_URL`` -> ``memory://``
        (the local-profile default). A distributed or multi-worker deployment
        that resolves to ``memory://`` is rejected by
        :meth:`_enforce_deployment_topology`.
        """
        return self.STATE_URI or self.REDIS_URL or "memory://"

    @property
    def resolved_storage_uri(self) -> str:
        """Effective blob-storage URI: ``STORAGE_URI`` or the ``local://`` default.

        The scheme (``local`` or ``s3``) selects the ``StorageProvider`` backend in
        :func:`jasil.container.build_platform`.
        """
        return self.STORAGE_URI or "local://"

    @property
    def resolved_events_uri(self) -> str:
        """Effective event-bus URI: ``EVENTS_URI`` -> ``REDIS_URL`` -> ``memory://``.

        The scheme (``memory`` or ``redis``) selects the ``EventBusProvider`` backend
        in :func:`jasil.container.build_platform`.
        """
        return self.EVENTS_URI or self.REDIS_URL or "memory://"

    @property
    def resolved_lock_uri(self) -> str:
        """Effective coordination-lock URI: ``LOCK_URI`` or the profile default.

        Defaults to ``noop://`` for a single-process ``local`` deployment and to
        ``postgres-advisory://`` (the main database) whenever the topology runs
        more than one process — the ``distributed`` profile *or* a multi-worker
        ``local`` deployment — so the default never coordinates scheduled jobs
        with a no-op lock. The scheme (``noop`` or ``postgres-advisory``) selects
        the ``LockProvider`` backend in
        :func:`jasil.container.build_platform`. An explicit
        ``LOCK_URI=noop://`` under a multi-process topology is rejected by
        :meth:`_enforce_deployment_topology`.
        """
        if self.LOCK_URI:
            return self.LOCK_URI
        if self.resolved_deployment_topology.multi_process:
            return "postgres-advisory://"
        return "noop://"

    @property
    def resolved_shutdown_drain_seconds(self) -> int:
        """Effective drain after SIGTERM: ``SHUTDOWN_DRAIN_SECONDS`` or the profile default.

        The ``local`` profile defaults to none: a single container has no replica to move its traffic to, and a drain
        would use up the 10 seconds Docker gives it to stop. Every other profile defaults to 10 seconds.
        """
        if self.SHUTDOWN_DRAIN_SECONDS is not None:
            return self.SHUTDOWN_DRAIN_SECONDS
        return 0 if self.DEPLOYMENT_PROFILE is platform_profile.DeploymentProfile.LOCAL else 10

    @property
    def job_worker_mode(self) -> platform_profile.JobWorkerMode:
        """Where durable-job consumers run.

        Standalone when jobs are enabled and the API leaves consuming to dedicated
        ``APP_ROLE=worker`` processes (``JOBS_RUN_IN_PROCESS_WORKER=false``); the
        worker processes then count toward the deployment's process count.
        """
        if self.JOBS_ENABLED and not self.JOBS_RUN_IN_PROCESS_WORKER:
            return platform_profile.JobWorkerMode.STANDALONE
        return platform_profile.JobWorkerMode.IN_PROCESS

    @property
    def resolved_deployment_topology(self) -> platform_profile.DeploymentTopology:
        """Resolved deployment shape (profile, web worker count, job worker mode)."""
        return platform_profile.resolve_topology(
            profile=self.DEPLOYMENT_PROFILE, web_workers=self.WEB_WORKERS, job_worker_mode=self.job_worker_mode
        )

    @property
    def single_log_writer(self) -> bool:
        """Whether one process alone writes ``{LOGS_DIR}/app.log``.

        Only then can the file be rotated safely and read back as the whole log.
        """
        return not self.resolved_deployment_topology.multi_process

    @property
    def logs_viewer_enabled(self) -> bool:
        """Whether admins may read the application log through the API.

        Off for the public demo and wherever several processes write logs, which
        belong in the platform's log collection rather than in one local file.
        """
        return self.ENVIRONMENT != "demo" and self.single_log_writer

    # The ``substrate_*_uri`` properties below are what the platform substrate is
    # handed; the ``resolved_*`` ones above fold in the host's fallbacks for the
    # application's own use. They differ deliberately: only the ``local`` profile
    # is entitled to a default capability URI, so under any other profile an
    # unconfigured capability stays ``None`` rather than silently becoming
    # process-local. ``_enforce_deployment_topology`` refuses that boot, which is
    # what keeps the failure here — naming the environment variable — instead of
    # inside the substrate, naming the field it maps to.

    @property
    def _substrate_keeps_host_fallbacks(self) -> bool:
        """Whether the substrate gets the host's fallbacks instead of bare settings.

        Only in ``development``, so a developer can run any profile without
        standing up its infrastructure — the same escape hatch
        :meth:`_enforce_deployment_topology` grants.
        """
        return self.ENVIRONMENT == "development"

    @property
    def substrate_state_uri(self) -> str | None:
        """``state_uri`` as handed to the substrate."""
        return self.resolved_state_uri if self._substrate_keeps_host_fallbacks else (self.STATE_URI or self.REDIS_URL)

    @property
    def substrate_storage_uri(self) -> str | None:
        """``storage_uri`` as handed to the substrate."""
        return self.resolved_storage_uri if self._substrate_keeps_host_fallbacks else self.STORAGE_URI

    @property
    def substrate_events_uri(self) -> str | None:
        """``events_uri`` as handed to the substrate."""
        return self.resolved_events_uri if self._substrate_keeps_host_fallbacks else (self.EVENTS_URI or self.REDIS_URL)

    @property
    def substrate_lock_uri(self) -> str | None:
        """``lock_uri`` as handed to the substrate.

        Keeps Endurain's multi-process default rather than leaving it unset: the
        substrate defaults the lock to ``noop://`` for the whole ``local``
        profile, but a multi-worker deployment has scheduled jobs to coordinate.
        """
        if self._substrate_keeps_host_fallbacks:
            return self.resolved_lock_uri
        if self.LOCK_URI:
            return self.LOCK_URI
        return "postgres-advisory://" if self.resolved_deployment_topology.multi_process else None

    def _unconfigured_capability_issues(self) -> list[str]:
        """Return an issue per capability URI a non-``local`` profile leaves unset.

        Only ``local`` has capability defaults. Every other profile must name its
        shared infrastructure, and the substrate refuses to guess one — so
        catching it here is what makes this validator strictly stronger than the
        substrate's own check, and therefore always the one that fires.
        """
        if self.DEPLOYMENT_PROFILE is platform_profile.DeploymentProfile.LOCAL:
            return []
        return [
            f"{label} must be set explicitly for the '{self.DEPLOYMENT_PROFILE.value}' deployment profile; "
            "only the 'local' profile has a default"
            for label, uri in (
                ("STATE_URI/REDIS_URL", self.substrate_state_uri),
                ("EVENTS_URI/REDIS_URL", self.substrate_events_uri),
                ("STORAGE_URI", self.substrate_storage_uri),
                ("LOCK_URI", self.substrate_lock_uri),
            )
            if not uri
        ]

    @model_validator(mode="after")
    def _enforce_deployment_topology(self) -> Self:
        """Fail fast when a shared-state deployment is wired to process-local infrastructure.

        A ``distributed`` or multi-worker deployment cannot use process-local
        memory for the cross-process backends (rate-limit / auth-security / MFA
        state and the event bus) — they would diverge silently across processes —
        nor an in-process ``noop`` coordination lock, or every process would run
        every scheduled job. A ``distributed`` deployment also cannot use the
        local filesystem for blob storage or for the copies of the audit checkpoints,
        because replicas do not share a disk.
        A profile other than ``local`` additionally has to name each capability
        outright, because only ``local`` carries defaults.

        Raising here aborts ``Settings`` construction so the misconfiguration
        surfaces at boot rather than at request time, naming the environment
        variable at fault rather than the substrate field it maps to. That is the
        only reason this duplicates a check the substrate also runs on the
        settings it is handed: this one must stay **strictly stronger**, so the
        substrate's can never be the one that fires. ``tests/core`` pins that —
        anything ``Settings`` accepts, the substrate must resolve.

        ``development`` is never fatal. The ``custom`` profile promises no
        defaults, but a process-local backend still contradicts the processes it
        declares, so it is held to the same rules. Multi-worker ``local``
        keeps local storage (shared host disk) but still needs a shared lock. The
        ``distributed`` profile also requires ``JOBS_ENABLED``: best-effort Redis
        delivery can lose events when a consumer crashes.
        """
        if self.ENVIRONMENT == "development":
            if self.WEB_WORKERS > 1 or self.DEPLOYMENT_PROFILE is not platform_profile.DeploymentProfile.LOCAL:
                logger.warning(
                    "ENVIRONMENT=development with WEB_WORKERS>1 or a non-local deployment profile: state and "
                    "event-bus fall back to per-process memory://, so rate-limit, auth lockout, MFA and WS-ticket "
                    "state diverge across workers, and durable events do not cross processes. Set STATE_URI/EVENTS_URI "
                    "or REDIS_URL to share them, or run single-process.",
                    extra=core_logger.context(console=True),
                )
            return self
        state_label = "STATE_URI" if self.STATE_URI else "REDIS_URL" if self.REDIS_URL else "STATE_URI/REDIS_URL"
        events_label = "EVENTS_URI" if self.EVENTS_URI else "REDIS_URL" if self.REDIS_URL else "EVENTS_URI/REDIS_URL"
        issues = self._unconfigured_capability_issues()
        issues += platform_capabilities.check_state_consistency(
            topology=self.resolved_deployment_topology,
            state_sources=[
                platform_capabilities.StateSource(state_label, self.resolved_state_uri),
                platform_capabilities.StateSource(events_label, self.resolved_events_uri),
            ],
        )
        issues += platform_capabilities.check_storage_consistency(
            topology=self.resolved_deployment_topology,
            storage_uri=self.resolved_storage_uri,
            storage_label="STORAGE_URI",
        )
        issues += platform_capabilities.check_audit_sink_consistency(
            topology=self.resolved_deployment_topology,
            sink_uri=self.AUDIT_EXTERNAL_SINK_URI or None,
            sink_label="AUDIT_EXTERNAL_SINK_URI",
        )
        issues += platform_capabilities.check_lock_consistency(
            topology=self.resolved_deployment_topology,
            lock_uri=self.resolved_lock_uri,
            lock_label="LOCK_URI",
        )
        if self.DEPLOYMENT_PROFILE is platform_profile.DeploymentProfile.DISTRIBUTED and not self.JOBS_ENABLED:
            issues.append(
                "JOBS_ENABLED must be true for the 'distributed' deployment profile; the Redis event bus has no "
                "retry and no recovery of a crashed consumer's in-flight events, so durable jobs (the transactional "
                "outbox) are the only delivery that cannot silently drop derived work"
            )
        if issues:
            raise ValueError("Inconsistent deployment configuration:\n" + "\n".join(f"  - {issue}" for issue in issues))
        return self

    @model_validator(mode="after")
    def _require_usable_backend_uris(self) -> Self:
        """Refuse a backend address the platform cannot build a backend from, in every environment.

        Only the addresses in use are judged: ``REDIS_URL`` is not read once ``STATE_URI`` and ``EVENTS_URI`` are set.

        Raises:
            ValueError: If an address has an unsupported scheme or is malformed.
        """
        addresses = [
            ("STATE_URI" if self.STATE_URI else "REDIS_URL", self.resolved_state_uri, core_backend_uris.STATE_SCHEMES),
            (
                "EVENTS_URI" if self.EVENTS_URI else "REDIS_URL",
                self.resolved_events_uri,
                core_backend_uris.EVENTS_SCHEMES,
            ),
            ("STORAGE_URI", self.resolved_storage_uri, core_backend_uris.STORAGE_SCHEMES),
            ("LOCK_URI", self.resolved_lock_uri, core_backend_uris.LOCK_SCHEMES),
        ]
        if self.AUDIT_EXTERNAL_SINK_URI:
            addresses.append(
                ("AUDIT_EXTERNAL_SINK_URI", self.AUDIT_EXTERNAL_SINK_URI, core_backend_uris.AUDIT_COPY_SCHEMES)
            )
        problems = [core_backend_uris.uri_problem(*address) for address in addresses]
        # REDIS_URL serves two capabilities, so its problem can be found twice.
        if found := dict.fromkeys(problem for problem in problems if problem):
            raise ValueError("\n".join(found))
        return self


settings = Settings()


# Derived module-level paths and runtime state.
SERVER_IMAGES_DIR = f"{settings.DATA_DIR}/{SERVER_IMAGES_URL_PATH}"

FILES_BULK_IMPORT_DIR = f"{settings.FILES_DIR}/bulk_import"
# Landing spot for an upload's stream, between the request receiving the bytes
# and the platform StorageProvider taking ownership of them. This is the only
# upload directory the application itself manages: the staged blob then lives
# under the provider's ``activity_files/upload_staging`` area, which is a
# directory the local backend creates on demand and is not a directory at all
# on S3. Kept under DATA_DIR rather than the system temp dir because an
# activity file can be up to 200 MiB.
FILES_UPLOAD_INCOMING_DIR = f"{settings.FILES_DIR}/upload_incoming"


def bulk_import_dir_for(user_id: uuid.UUID) -> str:
    """Return the bulk-import drop directory belonging to one user.

    Bulk import scans only this directory, so on a multi-user server an
    import never ingests another user's files and never attributes activities
    to the wrong user. Each user's own directory makes that impossible by
    construction rather than by convention.

    Args:
        user_id: The owning user's id. The UUID type keeps the value to one path segment.

    Returns:
        Absolute path of that user's bulk-import directory.
    """
    return f"{FILES_BULK_IMPORT_DIR}/{user_id}"


# Secret loading and environment validation
def read_secret(
    env_var_name: str,
    default_value: str | None = None,
) -> str | None:
    """Read secret from environment variable or file.

    Args:
        env_var_name: Name of environment variable.
        default_value: Default value if not found.

    Returns:
        Secret value or default if not found.

    Raises:
        EnvironmentError: If secret file is unsafe or
            unreadable.
    """
    # First, try to get the value directly from environment variable
    env_value = os.environ.get(env_var_name)
    if env_value is not None:
        return env_value

    # If not found, try to get from _FILE variant
    file_env_var = f"{env_var_name}_FILE"
    file_path_str = os.environ.get(file_env_var)

    if file_path_str:
        try:
            file_path = Path(file_path_str).resolve()

            # Security: Validate file path to prevent path traversal
            if not _is_safe_path(file_path):
                logger.error(
                    "Unsafe secret file path detected", extra=core_logger.context(console=True, env_var=file_env_var)
                )
                raise OSError(f"Unsafe file path for {file_env_var}")

            # Check if file exists and is readable
            if not file_path.exists():
                logger.error("Secret file not found", extra=core_logger.context(console=True, env_var=file_env_var))
                raise OSError(f"Secret file not found for {file_env_var}")

            if not file_path.is_file():
                logger.error("Secret path is not a file", extra=core_logger.context(console=True, env_var=file_env_var))
                raise OSError(f"Secret path is not a file for {file_env_var}")

            # Security: Check file permissions (should not be world-readable)
            file_stat = file_path.stat()
            if file_stat.st_mode & stat.S_IROTH:
                logger.warning(
                    f"Secret file is world-readable for {file_env_var}", extra=core_logger.context(console=True)
                )

            # Security: limit file size to prevent memory exhaustion.
            if file_stat.st_size > 65536:  # 64KB
                logger.error("Secret file too large", extra=core_logger.context(console=True, env_var=file_env_var))
                raise OSError(f"Secret file too large for {file_env_var}")

            # Read the secret file
            with file_path.open("r", encoding="utf-8") as secret_file:
                content = secret_file.read().strip()

                if content:
                    logger.debug(
                        f"Successfully loaded secret from file for {env_var_name}",
                        extra=core_logger.context(console=True),
                    )
                    return content
                else:
                    logger.warning(
                        "Secret file is empty", extra=core_logger.context(console=True, env_var=file_env_var)
                    )

        except (OSError, UnicodeDecodeError) as e:
            # Log error without exposing file path details
            logger.error(
                f"Error reading secret file for {file_env_var}: {type(e).__name__}",
                extra=core_logger.context(console=True),
            )
            raise OSError(f"Error reading secret file for {file_env_var}") from e
        except Exception as e:
            logger.error(
                f"Unexpected error reading secret for {file_env_var}: {type(e).__name__}",
                extra=core_logger.context(console=True),
            )
            raise OSError(f"Unexpected error reading secret for {file_env_var}") from e

    # If neither environment variable nor file is found, return default
    return default_value


def _is_safe_path(file_path: Path) -> bool:
    """Validate if file path is safe to access.

    Args:
        file_path: Path to validate.

    Returns:
        True if path is safe, False otherwise.
    """
    try:
        # Resolve symlinks so comparisons are consistent across platforms
        # (e.g. /var/run → /private/var/run on macOS).
        resolved = Path(str(file_path)).resolve()

        # Allow common Docker secrets locations (resolve them too so that
        # e.g. /var/run/secrets → /private/var/run/secrets on macOS).
        allowed_dirs = [
            Path("/run/secrets").resolve(),  # Standard Docker secrets mount point
            Path("/var/run/secrets").resolve(),  # Alternative Docker secrets location
            Path("/secrets").resolve(),  # Custom secrets directory
        ]

        # For development, also allow the system temp dir and cwd.
        if settings.ENVIRONMENT == "development":
            allowed_dirs.append(Path(gettempdir()).resolve())
            allowed_dirs.append(Path.cwd().resolve())

        return any(resolved == allowed or resolved.is_relative_to(allowed) for allowed in allowed_dirs)

    except OSError, ValueError, TypeError:
        return False


_STANDARD_TO_URLSAFE_BASE64 = str.maketrans("+/", "-_")


def parse_key_list(raw_keys: str, name: str) -> list[str]:
    """Split a comma-separated key list into its trimmed keys.

    The first key signs or encrypts and every key verifies or decrypts, so a list lets the key be rotated.

    Args:
        raw_keys: Comma-separated keys; a single key is a list of one.
        name: The environment variable the list came from, for the error message.

    Returns:
        The keys in order, whitespace removed.

    Raises:
        ValueError: If an entry is empty.
    """
    keys = [key.strip() for key in raw_keys.split(",")]
    if not all(keys):
        raise ValueError(f"{name} contains an empty entry")
    return keys


def parse_fernet_keys(raw_keys: str) -> list[str]:
    """Split a comma-separated Fernet key list into URL-safe base64 keys.

    A key written in standard base64 spells two characters "+" and "/" where URL-safe base64 has "-" and "_";
    both spellings decode to the same key bytes, so each key is rewritten in URL-safe base64.

    Args:
        raw_keys: Comma-separated Fernet keys; a single key is a list of one.

    Returns:
        The keys in order, whitespace removed, in URL-safe base64.

    Raises:
        ValueError: If an entry is empty.
    """
    return [key.translate(_STANDARD_TO_URLSAFE_BASE64) for key in parse_key_list(raw_keys, "FERNET_KEY")]


def validate_fernet_key(fernet_key: str | None) -> bool:
    """Validate the Fernet encryption key, or every key of a comma-separated list.

    Args:
        fernet_key: Fernet key, or comma-separated Fernet keys, to validate.

    Returns:
        True if every key is valid, False otherwise.
    """
    if not fernet_key:
        logger.error("FERNET_KEY is not set or empty", extra=core_logger.context(console=True))
        return False

    try:
        for key in parse_fernet_keys(fernet_key):
            Fernet(key.encode("utf-8"))

        if "+" in fernet_key or "/" in fernet_key:
            logger.warning(
                "FERNET_KEY contains '+' or '/', which a URL-safe base64 key does not use. It works, but generate a "
                "new key with the Secret Generators (https://docs.endurain.com/tools/#secret-generators) and rotate "
                "to it (https://docs.endurain.com/getting-started/storage-and-backups/#rotating-the-encryption-key)",
                extra=core_logger.context(console=True),
            )

        logger.debug("FERNET_KEY validation successful", extra=core_logger.context(console=True))
        return True
    except ValueError as err:
        logger.error(
            f"FERNET_KEY validation failed: {err}",
            extra=core_logger.context(console=True),
        )
        return False


def validate_log_level(log_level: str) -> bool:
    """Validate log level string.

    Args:
        log_level: Log level to validate.

    Returns:
        True if log level is valid, False otherwise.
    """
    valid_levels = {"critical", "error", "warning", "info", "debug", "trace"}
    if log_level.lower() in valid_levels:
        return True
    else:
        allowed_values = ", ".join(sorted(valid_levels))
        logger.error(
            f"Log level '{log_level}' is invalid. Must be one of: {allowed_values}",
            extra=core_logger.context(console=True),
        )
        return False


def check_required_env_vars() -> None:
    """Validate required environment variables are set.

    Raises:
        EnvironmentError: If required variables missing.
    """
    # Secrets that support both direct env vars and _FILE variants
    secret_vars = ["DB_PASSWORD", "SECRET_KEY", "FERNET_KEY"]

    # Non-secret required vars that must be set directly
    required_env_vars = [
        "ENDURAIN_HOST",
    ]

    # Check secret variables. Direct env var or _FILE must be present.
    for var in secret_vars:
        file_var = f"{var}_FILE"
        if var not in os.environ and file_var not in os.environ:
            message = f"Missing required environment variable: {var} (or {file_var} for Docker secrets)"
            logger.error(message, extra=core_logger.context(console=True))
            raise OSError(message)

    # Check non-secret required variables
    for var in required_env_vars:
        if var not in os.environ:
            message = f"Missing required environment variable: {var}"
            logger.error(message, extra=core_logger.context(console=True))
            raise OSError(message)

    for var, (published, command) in PUBLISHED_EXAMPLE_SECRETS.items():
        value = read_secret(var)
        if value is not None and not published.isdisjoint(key.strip() for key in value.split(",")):
            message = (
                f"{var} is the example value published in .env.example, which anyone can read. "
                f"Generate a new value with '{command}'."
            )
            logger.error(message, extra=core_logger.context(console=True))
            raise ValueError(message)

    # Validate FERNET_KEY if it's available
    fernet_key = read_secret("FERNET_KEY")
    if fernet_key:
        is_valid = validate_fernet_key(fernet_key)
        if not is_valid:
            message = "FERNET_KEY validation failed. Please check the key format and regenerate if necessary."
            logger.warning(message, extra=core_logger.context(console=True))
            raise ValueError(message)

    secret_key = read_secret("SECRET_KEY")
    if secret_key is not None:
        try:
            secret_keys = parse_key_list(secret_key, "SECRET_KEY")
        except ValueError as err:
            logger.error(str(err), extra=core_logger.context(console=True))
            raise
        if any(len(key) < MIN_SECRET_KEY_LENGTH for key in secret_keys):
            message = (
                f"SECRET_KEY must be at least {MIN_SECRET_KEY_LENGTH} characters. "
                "Generate one with 'openssl rand -hex 32'."
            )
            logger.error(message, extra=core_logger.context(console=True))
            raise ValueError(message)
        if any(len(set(key)) < MIN_SECRET_KEY_DISTINCT_CHARACTERS for key in secret_keys):
            message = (
                f"SECRET_KEY must use at least {MIN_SECRET_KEY_DISTINCT_CHARACTERS} distinct characters; "
                "a key with so few distinct characters is easy to guess. Generate one with 'openssl rand -hex 32'."
            )
            logger.error(message, extra=core_logger.context(console=True))
            raise ValueError(message)

    validate_log_level(settings.LOG_LEVEL)


#: Hosts for which plain ``http`` is not worth a warning.
LOOPBACK_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})


def warn_unsafe_settings() -> None:
    """Log the startup settings that are accepted but unwise.

    Plain ``http`` for ``ENDURAIN_HOST`` is allowed except on a loopback host.
    """
    parts = urlsplit(settings.ENDURAIN_HOST)
    if parts.scheme == "http" and parts.hostname not in LOOPBACK_HOSTS:
        logger.warning(
            "ENDURAIN_HOST uses plain http: tokens, cookies and links travel unencrypted. Serve Endurain over https.",
            extra=core_logger.context(console=True),
        )


#: Variables the v2027.1 upgrade stores in the server settings, and that nothing reads afterwards, by the setting that
#: replaces each.
IMPORTED_ENV_VARS: dict[str, str] = {
    "EVENT_LOG_RETENTION_DAYS": "event_log_retention_days",
    "JOBS_RETENTION_DAYS": "jobs_retention_days",
}


def warn_imported_env_vars() -> None:
    """Warn about each variable of ``IMPORTED_ENV_VARS`` that is still set.

    It does not refuse to start, as :func:`check_deprecated_env_vars` does: the upgrade needs the variable set to
    import it.
    """
    for name, setting in IMPORTED_ENV_VARS.items():
        if name in os.environ:
            logger.warning(
                f"{name} is deprecated. The upgrade to v2027.1 saves its value to the server setting {setting}, and "
                "changing the variable afterwards does nothing. Remove it once the upgrade has finished: the "
                "release after v2027.1 refuses to start while it is set.",
                extra=core_logger.context(console=True),
            )


# Environment variables retired in v0.19.x, v0.20.0, v0.21.0 and v0.22.0. Maps the removed variable
# name to a short, actionable remediation string. These are validated by
# ``check_deprecated_env_vars`` at startup: because ``Settings`` uses
# ``extra="ignore"``, a stale value would otherwise be silently dropped, leaving
# the operator with no feedback that their configuration no longer takes effect.
DEPRECATED_ENV_VARS: dict[str, str] = {
    "UID": (
        "no longer read at runtime. The container runs as the non-root 'appuser' (UID/GID 1000). "
        "For a custom UID/GID set 'user: \"<UID>:<GID>\"' in docker-compose and "
        "chown the host bind mounts accordingly."
    ),
    "GID": (
        "no longer read at runtime. The container runs as the non-root 'appuser' (UID/GID 1000). "
        "For a custom UID/GID set 'user: \"<UID>:<GID>\"' in docker-compose and "
        "chown the host bind mounts accordingly."
    ),
    "FRONTEND_PROTOCOL": (
        "removed. ENVIRONMENT is now the single source of truth for the cookie "
        "'Secure' flag across login, refresh, and SSO. Use ENVIRONMENT=production "
        "(or demo) to serve over HTTPS."
    ),
    # Retired in v0.20.0. Refusing to start matters more here than for the
    # others: both used to point rate-limit counters and auth lockout state at
    # Redis, and silently ignoring them downgrades those to per-process memory —
    # brute-force protection that no longer sees the other workers.
    "RATE_LIMIT_STORAGE_URI": (
        "replaced by REDIS_URL (or STATE_URI). One shared state backend now "
        "serves rate-limit counters, auth lockout, pending MFA and websocket "
        "tickets. Set REDIS_URL to the value this held."
    ),
    "AUTH_SECURITY_STORAGE_URI": (
        "replaced by REDIS_URL (or STATE_URI). One shared state backend now "
        "serves rate-limit counters, auth lockout, pending MFA and websocket "
        "tickets. Set REDIS_URL to the value this held."
    ),
    # Retired in v0.21.0. A scheme list said which apps could receive a sign-in redirect; ignoring a leftover value
    # would leave the operator believing it still limits them.
    "ALLOWED_REDIRECT_SCHEMES": (
        "removed. List the exact redirect addresses in ALLOWED_REDIRECT_URIS instead, for example "
        "ALLOWED_REDIRECT_URIS=com.endurain.endurain:/auth/sso/callback."
    ),
    # Retired in v0.22.0. These settings live in the database and are edited in the admin UI. v0.21 imported a
    # leftover value on first start; ignoring one now would leave the operator believing it still takes effect.
    **dict.fromkeys(
        (
            "ACCESS_TOKEN_EXPIRE_MINUTES",
            "REFRESH_TOKEN_EXPIRE_DAYS",
            "SESSION_IDLE_TIMEOUT_ENABLED",
            "SESSION_IDLE_TIMEOUT_HOURS",
            "SESSION_ABSOLUTE_TIMEOUT_HOURS",
        ),
        "no longer read. Set the session and token lifetimes in Server settings > Access & security > Sessions.",
    ),
    "READ_NOTIFICATION_RETENTION_DAYS": ("no longer read. Set it in Server settings > General > Data retention."),
    **dict.fromkeys(
        (
            "REVERSE_GEO_PROVIDER",
            "PHOTON_API_HOST",
            "PHOTON_API_USE_HTTPS",
            "NOMINATIM_API_HOST",
            "NOMINATIM_API_USE_HTTPS",
            "GEOCODES_MAPS_API",
            "REVERSE_GEO_RATE_LIMIT",
        ),
        "no longer read. Set reverse geocoding (service, host, HTTPS, rate limit and API key) in "
        "Server settings > Maps & location > Reverse geocoding.",
    ),
    **dict.fromkeys(
        (
            "SMTP_HOST",
            "SMTP_PORT",
            "SMTP_USERNAME",
            "SMTP_FROM",
            "SMTP_SECURE",
            "SMTP_SECURE_TYPE",
            "SMTP_PASSWORD",
            "SMTP_PASSWORD_FILE",
        ),
        "no longer read. Set the mail server (host, port, security, username, sender and password) in "
        "Server settings > Email.",
    ),
    # Retired in v0.22.0. The signing algorithm is fixed at HS256, so there is nothing left to configure.
    **dict.fromkeys(
        ("ALGORITHM", "ALGORITHM_FILE"),
        "removed. Tokens are always signed with HS256; there is nothing to configure.",
    ),
}


def check_deprecated_env_vars() -> None:
    """Abort startup when retired environment variables are still set.

    Variables removed in v0.19.x, v0.20.0, v0.21.0 and v0.22.0 are silently ignored by ``Settings``
    (``extra="ignore"``), so a leftover value would give the operator no
    feedback. Every offending variable is collected and reported together
    so the deployment can be fixed in a single pass rather than one restart
    at a time.

    Raises:
        EnvironmentError: If any deprecated variable is present in the
            process environment.
    """
    found = [name for name in DEPRECATED_ENV_VARS if name in os.environ]
    if not found:
        return

    logger.error(
        "Deprecated environment variable(s) detected. Endurain will not start "
        "until they are removed from your configuration:",
        extra=core_logger.context(console=True),
    )
    for name in found:
        logger.error(f"  - {name}: {DEPRECATED_ENV_VARS[name]}", extra=core_logger.context(console=True))

    message = (
        f"Deprecated environment variable(s) in use: {', '.join(found)}. "
        "Remove them and restart. See "
        "https://docs.endurain.com/getting-started/advanced-setup/"
        "#supported-environment-variables"
    )
    raise OSError(message)


def check_required_dirs() -> None:
    """Ensure required directories exist and are valid.

    Raises:
        EnvironmentError: If directory is not valid.
    """
    required_dirs = [
        settings.DATA_DIR,
        SERVER_IMAGES_DIR,
        settings.FILES_DIR,
        FILES_BULK_IMPORT_DIR,
        FILES_UPLOAD_INCOMING_DIR,
        settings.LOGS_DIR,
    ]

    for required_dir in required_dirs:
        try:
            # ``exist_ok``: replicas sharing a data volume start together and create the same directories, so one
            # may appear between a check and a create. A file in its place still raises FileExistsError.
            Path(required_dir).mkdir(parents=True, exist_ok=True)
        except FileExistsError as err:
            logger.error(
                f"Required directory is not a directory: {required_dir}", extra=core_logger.context(console=True)
            )
            raise OSError(f"Required directory is not a directory: {required_dir}") from err


def check_worker_role() -> None:
    """Refuse the settings a dedicated job worker (``APP_ROLE=worker``) cannot run with.

    Raises:
        EnvironmentError: If ``JOBS_ENABLED`` is false, since a worker has no queue to drain without it.
    """
    if not settings.JOBS_ENABLED:
        message = "APP_ROLE=worker requires JOBS_ENABLED=true; without durable jobs there is no queue to drain"
        logger.error(message, extra=core_logger.context(console=True))
        raise OSError(message)


def check_scheduler_role() -> None:
    """Refuse the settings a dedicated scheduler (``APP_ROLE=scheduler``) cannot run with.

    Raises:
        EnvironmentError: If the deployment has no durable jobs or no shared state.
    """
    if not settings.supports_dedicated_scheduler:
        message = f"APP_ROLE=scheduler requires {DEDICATED_SCHEDULER_REQUIREMENT}"
        logger.error(message, extra=core_logger.context(console=True))
        raise OSError(message)


def check_environment() -> None:
    """Validate the environment any process starts in, the command line included.

    Refuses retired and missing environment variables, warns about imported variables and unsafe settings, and
    ensures the required directories. Logging is set up after it, so log routing reflects the validated settings.

    Raises:
        EnvironmentError: If a retired variable is set, a required one is missing or a directory is not valid.
    """
    check_deprecated_env_vars()
    check_required_env_vars()
    warn_imported_env_vars()
    warn_unsafe_settings()
    check_required_dirs()


#: Shortest time budget of one durable pass of long work, in seconds.
PASS_MIN_SECONDS = 30

#: A durable pass of long work lasts at most this fraction of the job lease.
PASS_LEASE_FRACTION = 3


def durable_pass_seconds() -> float:
    """Return the time budget of one pass of long work on a durable worker, which then continues the same job.

    Returns:
        A fraction of ``JOBS_LEASE_SECONDS``, never below ``PASS_MIN_SECONDS``, so a pass ends before its lease does
        and is never mistaken for a dead worker.
    """
    return float(max(PASS_MIN_SECONDS, settings.JOBS_LEASE_SECONDS // PASS_LEASE_FRACTION))
