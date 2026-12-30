"""Refuse the API while the stored data is upgraded to this release, so no client sees it half upgraded.

The upgrade (:mod:`migrations.upgrade_service`) runs in the background after startup; meanwhile every API request is
refused with ``503``, the ``upgrade-in-progress`` problem type and ``Retry-After``. The version, the health probes, the
upgrade's own status, the client configuration and the frontend files stay open, so a monitor sees the instance alive, a
load balancer keeps sending it requests and the frontend shows how far the upgrade is. The database says whether the
upgrade runs, so every replica answers alike; once a process has seen it done it stops asking, since an upgrade that is
done never runs again.
"""

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

import core.config as core_config
import core.exceptions as core_exceptions
import core.logger as core_logger
import migrations.upgrade_service as migrations_upgrade_service

logger = core_logger.get_logger(__name__)

#: Seconds a refused client is told to wait before it tries again.
RETRY_AFTER_SECONDS = 30

#: The API routes that answer while the upgrade runs.
_OPEN_PATHS = frozenset(
    f"{core_config.ROOT_PATH}{path}"
    for path in ("/about", "/health", "/health/live", "/health/ready", "/public/client-config", "/public/upgrade")
)


def _is_gated(path: str) -> bool:
    """Return whether a request path is an API route the upgrade closes.

    Args:
        path: The request path.

    Returns:
        True for a path under the API root other than the open routes; False for the frontend.
    """
    under_api = path == core_config.ROOT_PATH or path.startswith(f"{core_config.ROOT_PATH}/")
    return under_api and path not in _OPEN_PATHS


class UpgradeGateMiddleware:
    """Refuse an API request with a 503 problem document while the upgrade of the stored data runs."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap an ASGI application.

        Args:
            app: The application to gate.
        """
        self.app = app
        self._upgrade_done = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, or refuse it while the upgrade runs.

        A websocket is not gated: opening one needs a ticket from an API route, which the gate refuses.

        Args:
            scope: The ASGI connection scope.
            receive: Receives the request body.
            send: Sends the response.
        """
        if scope["type"] != "http" or self._upgrade_done or not _is_gated(scope["path"]):
            await self.app(scope, receive, send)
            return
        if await run_in_threadpool(migrations_upgrade_service.is_in_progress):
            await self._refuse(scope, receive, send)
            return
        self._upgrade_done = True
        logger.info(
            "The upgrade of the stored data is done; the API serves requests", extra=core_logger.context(console=True)
        )
        await self.app(scope, receive, send)

    @staticmethod
    async def _refuse(scope: Scope, receive: Receive, send: Send) -> None:
        """Answer 503 as a problem document with ``Retry-After``.

        Args:
            scope: The ASGI connection scope.
            receive: Receives the request body.
            send: Sends the response.
        """
        error = core_exceptions.UpgradeInProgressError
        response = core_exceptions.build_problem_response(
            request=Request(scope, receive),
            status_code=error.status_code,
            code=error.code,
            title=error.title,
            detail=error.default_detail,
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        )
        await response(scope, receive, send)
