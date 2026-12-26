"""Core metadata and static fallback routes."""

from datetime import UTC, datetime, timedelta
from typing import Literal

import jasil.audit as jasil_audit
import jasil.settings as jasil_settings
from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.routing import APIRoute
from jasil.providers import StateBackendUnavailableError
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.routing import Match
from starlette.types import Scope

import core.config as core_config
import core.dependencies as core_dependencies
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.scheduler as core_scheduler
import core.utils as core_utils

logger = core_logger.get_logger(__name__)

# Define the API router
router = APIRouter()


class LicenseInfo(BaseModel):
    """API license metadata.

    Attributes:
        name: License display name.
        identifier: SPDX license identifier.
        url: Public license URL.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    identifier: str
    url: str


class AboutResponse(BaseModel):
    """API metadata returned by the about endpoint.

    Attributes:
        name: API display name.
        version: API version string.
        license: License metadata.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    version: str
    license: LicenseInfo


@router.get(
    core_config.ROOT_PATH + "/about",
    response_model=AboutResponse,
)
async def about() -> AboutResponse:
    """Returns metadata information about the Endurain API."""
    return AboutResponse(
        name="Endurain API",
        version=core_config.API_VERSION,
        license=LicenseInfo(
            name=core_config.LICENSE_NAME,
            identifier=core_config.LICENSE_IDENTIFIER,
            url=core_config.LICENSE_URL,
        ),
    )


class ClientConfig(BaseModel):
    """What the web app must know before it can use the API."""

    model_config = ConfigDict(frozen=True)

    public_address: str = Field(description="Address users reach the server at (`ENDURAIN_HOST`)")


@router.get(core_config.ROOT_PATH + "/public/client-config", response_model=ClientConfig)
async def read_client_config() -> ClientConfig:
    """Return the deployment configuration the web app reads when it starts (unauthenticated).

    It does not touch the database, and keeps answering while the server upgrades its stored data.
    """
    return ClientConfig(public_address=core_config.settings.ENDURAIN_HOST)


class HealthResponse(BaseModel):
    """Health of the dependencies this process needs.

    Attributes:
        status: ``ok``, or ``degraded`` when the shared state backend is unreachable or the audit trail
            is unhealthy.
        state: Whether the shared state backend (rate limits, claims, tickets) answers.
        audit: Whether the audit trail is healthy: tomorrow's partition exists, the latest checkpoint is
            recent and no audit record failed to write recently.
    """

    model_config = ConfigDict(frozen=True)

    status: Literal["ok", "degraded"]
    state: Literal["ok", "unavailable"]
    audit: Literal["ok", "degraded"]


#: Seconds a monitor is told to wait before probing an instance whose database does not answer.
_HEALTH_RETRY_AFTER_SECONDS = 5

#: Key the health probe reads. It is never written, so the probe leaves nothing in the backend.
_STATE_PROBE_KEY = "endurain:health:probe"


#: How old the latest sealed checkpoint, or how recent a failed refusal-row write, may be before the audit
#: trail counts as degraded.
_AUDIT_HEALTH_WINDOW = timedelta(hours=1)

#: When this process started, to tell a first checkpoint still on its way from one that never comes.
_PROCESS_STARTED_AT = datetime.now(UTC)


def _first_checkpoint_deadline(audit: jasil_settings.AuditSettings) -> timedelta:
    """How long after the start the first checkpoint is due: one window, its grace and one maintenance run.

    Args:
        audit: The audit settings, whose window and grace decide when a window can be sealed.

    Returns:
        The longest time a healthy instance runs without a sealed checkpoint.
    """
    return timedelta(
        minutes=audit.checkpoint_window_minutes
        + audit.checkpoint_grace_minutes
        + core_scheduler.AUDIT_MAINTENANCE_MINUTES
    )


def _audit_degraded_reason() -> str | None:
    """Find why the audit trail is unhealthy.

    Startup creates the partitions without sealing a checkpoint, so a scheduler that never runs shows as a
    checkpoint never sealed. That is flagged once the first one is overdue: the first start writes an
    ``audit.catalog.sync`` row, so every instance has a window to seal.

    Returns:
        A fixed description of the first problem found, or ``None`` when the audit trail is healthy or
        disabled.
    """
    audit = jasil_settings.get_settings().audit
    if not audit.enabled:
        return None
    try:
        audit_health = jasil_audit.get_audit_health()
    except (SQLAlchemyError, RuntimeError) as err:
        return f"the audit health could not be read ({type(err).__name__})"
    now = datetime.now(UTC)
    furthest_partition_date = audit_health["furthest_partition_date"]
    if furthest_partition_date is None or furthest_partition_date < now.date() + timedelta(days=1):
        return "tomorrow's audit partition does not exist"
    last_checkpoint_at = audit_health["last_checkpoint_at"]
    if last_checkpoint_at is None and now - _PROCESS_STARTED_AT > _first_checkpoint_deadline(audit):
        return "no audit checkpoint has ever been sealed"
    if last_checkpoint_at is not None and now - last_checkpoint_at > _AUDIT_HEALTH_WINDOW:
        return "the latest audit checkpoint is older than an hour"
    last_failure_at = audit_health["last_failure_at"]
    if last_failure_at is not None and now - last_failure_at <= _AUDIT_HEALTH_WINDOW:
        return "an audit record failed to write within the last hour"
    return None


@router.get(core_config.ROOT_PATH + "/health", response_model=HealthResponse)
def health(db: core_dependencies.DbSession, state: core_dependencies.PlatformState) -> HealthResponse:
    """Liveness check that needs a database connection, and reports the shared state backend.

    Unlike ``/about``, this fails when the connection pool is exhausted or the
    database is unreachable, so orchestrators can detect a wedged instance. A state
    backend that does not answer does not fail it: the process still serves most
    routes (rate limits fall back to per-process counters), and restarting or
    de-routing replicas would not bring the backend back. It answers 200 with
    ``degraded`` so a monitor can alert on the body. An unhealthy audit trail does the same.
    """
    try:
        db.execute(text("SELECT 1"))
    except Exception as err:
        unavailable = core_exceptions.ServiceUnavailableError("Database unavailable")
        unavailable.headers = {"Retry-After": str(_HEALTH_RETRY_AFTER_SECONDS)}
        raise unavailable from err
    state_ok = True
    try:
        state.get(_STATE_PROBE_KEY)
    except StateBackendUnavailableError as err:
        logger.debug("The shared state backend did not answer the health probe", exc_info=err)
        state_ok = False
    audit_reason = _audit_degraded_reason()
    if audit_reason is not None:
        logger.debug("The audit trail is degraded: %s", audit_reason)
    audit_ok = audit_reason is None
    return HealthResponse(
        status="ok" if state_ok and audit_ok else "degraded",
        state="ok" if state_ok else "unavailable",
        audit="ok" if audit_ok else "degraded",
    )


# NOTE: there is deliberately no ``/server_images/{img}``, ``/user_images/{user_img}``,
# ``/activity_media/{media}`` or ``/activity_thumbnails/{thumbnail}`` route here.
# All three serve private user data and are reachable only through their
# token-gated routes. A filename-addressed route beside them is a full bypass of
# that gate, and for user photos, stored as ``{user_id}.{ext}``, it would
# enumerate the entire user base.


class _GetOnlyRoute(APIRoute):
    """A route that only a ``GET`` matches, so another method on a path it covers falls through to a 404.

    Starlette remembers a route that matches a path but not the method as a partial match, and answers ``405`` from
    the first one it finds. The frontend fallback covers every path, so it would turn every unknown path into a 405
    for a method other than ``GET``.
    """

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        """Match a request, treating a method mismatch as no match.

        Args:
            scope: The ASGI scope of the request.

        Returns:
            The match and the scope entries it adds.
        """
        match, child_scope = super().matches(scope)
        return (Match.NONE, {}) if match == Match.PARTIAL else (match, child_scope)


def serves_frontend(path: str) -> bool:
    """Tell whether this process answers a request path with the frontend.

    Args:
        path: The request path, with or without its leading slash.

    Returns:
        False for the API root, ``.well-known`` and anything under them, which no frontend file answers, and for every
        path when another server hands out the frontend (``SERVE_FRONTEND=false``).
    """
    if not core_config.settings.SERVE_FRONTEND:
        return False
    path = path.lstrip("/")
    api_prefix = core_config.ROOT_PATH.strip("/")
    return not (path in (api_prefix, ".well-known") or path.startswith((f"{api_prefix}/", ".well-known/")))


def frontend_not_found(
    path: str,
) -> FileResponse:
    """Return the requested frontend asset or the app index.

    A path under the API prefix or ``.well-known`` is a 404, since no route serves it, and so is a requested
    asset that does not exist. With ``SERVE_FRONTEND=false`` every path is.
    """
    if not serves_frontend(path):
        raise core_exceptions.NotFoundError("Resource not found")

    if "." in path.split("/")[-1]:
        result = core_utils.return_frontend_index(path)
        if result is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Resource not found",
            )
        return result

    result = core_utils.return_frontend_index("index.html")
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Frontend index not found",
        )
    # It names the hashed files of one build, so a browser must not reuse it after an update without asking.
    result.headers["Cache-Control"] = "no-cache"
    return result


# Registered last, so every API route is tried before the frontend fallback.
router.add_api_route(
    "/{path:path}",
    frontend_not_found,
    methods=["GET"],
    include_in_schema=False,
    response_class=FileResponse,
    route_class_override=_GetOnlyRoute,
)
