"""The liveness and readiness probes of the API.

Neither is rate limited: the limiter keeps its counters in the shared state, and a probe it refused or held up would
take a healthy replica out.
"""

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

import core.exceptions as core_exceptions
import core.rate_limit as core_rate_limit
import probes as health_probes

router = APIRouter()

#: Seconds a client is told to wait before it probes an instance that is not ready again.
_RETRY_AFTER_SECONDS = 5


class ProbeResponse(BaseModel):
    """The answer of a probe that passes.

    Attributes:
        status: Always ``ok``; a probe that fails answers 503.
    """

    model_config = ConfigDict(frozen=True)

    status: Literal["ok"] = "ok"


@router.get(health_probes.LIVE_PATH, response_model=ProbeResponse)
@core_rate_limit.limiter.exempt
async def live() -> ProbeResponse:
    """Answers 200 while the process can answer a request.

    It checks no dependency, so a database or Redis outage does not fail it. Restart an instance that stops
    answering. No rate limit applies.
    """
    return ProbeResponse()


@router.get(health_probes.READY_PATH, response_model=ProbeResponse)
@core_rate_limit.limiter.exempt
def ready(request: Request) -> ProbeResponse:
    """Answers 200 when the instance can serve requests.

    Answers 503 with `Retry-After` when the database does not answer, when its schema is older than this release, and
    from the moment the instance is told to stop. Send no requests to an instance that is not ready. No rate limit
    applies.
    """
    reason = health_probes.not_ready_reason(request.app.state.stopping)
    if reason is not None:
        not_ready = core_exceptions.ServiceUnavailableError(reason)
        not_ready.headers = {"Retry-After": str(_RETRY_AFTER_SECONDS)}
        raise not_ready
    return ProbeResponse()
