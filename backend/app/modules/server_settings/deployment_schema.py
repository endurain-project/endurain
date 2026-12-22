"""Pydantic shapes for the admin view of the deployment configuration.

Every field is listed here by hand, so a new setting stays out of the answer until someone decides it may be read.
A secret or a connection address never gets a field of its own: only whether it is set, and the kind of backend it
selects.
"""

from enum import StrEnum

import jasil.profile as jasil_profile
from pydantic import BaseModel, Field


class BackendKind(StrEnum):
    """What serves a capability of the platform."""

    MEMORY = "memory"
    REDIS = "redis"
    LOCAL = "local"
    S3 = "s3"
    FILE = "file"
    NOOP = "noop"
    POSTGRES_ADVISORY = "postgres-advisory"
    NONE = "none"


class BackendRead(BaseModel):
    """The backend of one capability, without its address."""

    kind: BackendKind = Field(description="Kind of backend in use")
    is_set: bool = Field(description="Whether an address is configured, rather than the default of the deployment")


class DeploymentBackendsRead(BaseModel):
    """The backend of each capability the processes of a deployment share."""

    state: BackendRead = Field(description="Shared short-lived state (`STATE_URI`, else `REDIS_URL`)")
    events: BackendRead = Field(description="Event bus (`EVENTS_URI`, else `REDIS_URL`)")
    storage: BackendRead = Field(description="File storage (`STORAGE_URI`)")
    lock: BackendRead = Field(description="Lock that lets one process run a scheduled job (`LOCK_URI`)")


class DeploymentJobsRead(BaseModel):
    """The durable-job settings; they have no effect while ``enabled`` is false."""

    enabled: bool = Field(description="Whether background work runs as durable jobs (`JOBS_ENABLED`)")
    in_process_worker: bool = Field(
        description="Whether the API process also runs jobs (`JOBS_RUN_IN_PROCESS_WORKER`); "
        "when false, a dedicated worker must run"
    )
    queues: list[str] | None = Field(
        description="Queues a dedicated worker with this configuration serves (`JOBS_QUEUES`); null for every queue"
    )
    max_attempts: int = Field(description="Attempts before a job is given up (`JOBS_MAX_ATTEMPTS`)")
    backoff_base_seconds: int = Field(description="First retry delay (`JOBS_BACKOFF_BASE_SECONDS`)")
    backoff_max_seconds: int = Field(description="Longest retry delay (`JOBS_BACKOFF_MAX_SECONDS`)")
    lease_seconds: int = Field(description="How long a silent worker keeps a job (`JOBS_LEASE_SECONDS`)")
    batch_size: int = Field(description="Most jobs a worker takes at once (`JOBS_BATCH_SIZE`)")
    poll_interval_seconds: float = Field(
        description="Wait between two looks at an empty queue (`JOBS_POLL_INTERVAL_SECONDS`)"
    )


class DeploymentNetworkRead(BaseModel):
    """What the deployment trusts, allows and limits on the network."""

    trusted_proxies: list[str] = Field(
        description="Proxies whose `X-Forwarded-For` is believed, as configured (`TRUSTED_PROXIES`)"
    )
    allowed_redirect_uris: list[str] = Field(
        description="Redirect addresses native apps may use, sorted (`ALLOWED_REDIRECT_URIS`)"
    )
    ssrf_allowed_hosts: list[str] = Field(
        description="Private hosts and ranges the server may call; refused entries are left out (`SSRF_ALLOWED_HOSTS`)"
    )
    csp_additional_connect_src: list[str] = Field(
        description="Extra `connect-src` sources of the Content-Security-Policy; refused entries are left out "
        "(`CSP_ADDITIONAL_CONNECT_SRC`)"
    )
    hsts_preload: bool = Field(description="Whether the HSTS header carries `preload` (`HSTS_PRELOAD`)")
    rate_limit_enabled: bool = Field(description="Whether requests are rate limited (`RATE_LIMIT_ENABLED`)")
    api_key_query_param_allowed: bool = Field(
        description="Whether an API key may travel in the query string (`ALLOW_API_KEY_QUERY_PARAM`)"
    )


class DeploymentAuditRead(BaseModel):
    """How the checkpoints of the audit trail are protected."""

    checkpoints_signed: bool = Field(description="Whether a signing key is set (`AUDIT_SIGNING_KEY`)")
    external_copy: BackendKind | None = Field(
        description="Kind of storage outside the database that gets a copy of every checkpoint "
        "(`AUDIT_EXTERNAL_SINK_URI`); null when there is none"
    )


class DeploymentRead(BaseModel):
    """The configuration the answering API process started with."""

    profile: jasil_profile.DeploymentProfile = Field(description="Deployment profile (`DEPLOYMENT_PROFILE`)")
    web_workers: int = Field(description="Web server processes of one API instance (`WEB_WORKERS`)")
    public_address: str = Field(description="Address users reach the server at (`ENDURAIN_HOST`)")
    timezone: str = Field(description="Time zone of the server (`TZ`)")
    log_level: str = Field(description="Lowest severity that is logged (`LOG_LEVEL`)")
    jobs: DeploymentJobsRead
    network: DeploymentNetworkRead
    backends: DeploymentBackendsRead
    audit: DeploymentAuditRead
