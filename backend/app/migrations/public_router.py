"""Unauthenticated route reporting how far the upgrade of the stored data is, which the API waits for."""

from fastapi import APIRouter, Request

import core.dependencies as core_dependencies
import core.rate_limit as core_rate_limit
import migrations.schema as migrations_schema
import migrations.upgrade_service as migrations_upgrade_service

router = APIRouter()


@router.get("", response_model=migrations_schema.UpgradeStatus)
@core_rate_limit.limiter.limit(core_rate_limit.PUBLIC_READ, key_func=core_rate_limit.client_network_key)
def read_upgrade_status(request: Request, state: core_dependencies.PlatformState) -> migrations_schema.UpgradeStatus:
    """Report whether the server is upgrading its stored data to this release, the step it is at and what is left.

    While the upgrade runs every other API route answers 503 with the `upgrade-in-progress` problem type; this route,
    `/about` and `/health` keep answering. The PUBLIC_READ per-IP rate limit applies.
    """
    return migrations_upgrade_service.read_status(state)
