"""Request dependency that tells who writes a health record."""

import uuid
from typing import Annotated

from fastapi import Depends

import modules.auth.dependencies as auth_dependencies
import modules.health.health_data_sources.contracts as health_data_sources_contracts


def get_writer(principal: auth_dependencies.CurrentPrincipal) -> health_data_sources_contracts.Writer:
    """Return the writer the request's credential names.

    Args:
        principal: The authenticated caller.

    Returns:
        The caller, with the API key when the request used one and the app the credential names.
    """
    api_key_id = uuid.UUID(principal.credential_id()) if principal.is_api_key() else None
    return health_data_sources_contracts.Writer(
        user_id=principal.user_id, api_key_id=api_key_id, app=principal.client_app()
    )


HealthWriter = Annotated[health_data_sources_contracts.Writer, Depends(get_writer)]
