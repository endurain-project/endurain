"""FastAPI dependencies for the COROS routes."""

from typing import Annotated

from fastapi import Depends

import core.dependencies as core_dependencies
import modules.coros.link_state_store as coros_link_state_store
import modules.coros.sync_state_store as coros_sync_state_store


def get_coros_link_state_store(
    state: core_dependencies.PlatformState,
) -> coros_link_state_store.CorosLinkStateStore:
    """Return the link state store over the platform state provider.

    Args:
        state: The platform state provider.

    Returns:
        The link state store.
    """
    return coros_link_state_store.CorosLinkStateStore(state)


def get_coros_sync_state_store(
    state: core_dependencies.PlatformState,
) -> coros_sync_state_store.CorosSyncStateStore:
    """Return the sync state store over the platform state provider.

    Args:
        state: The platform state provider.

    Returns:
        The sync state store.
    """
    return coros_sync_state_store.CorosSyncStateStore(state)


CorosLinkStateStoreDep = Annotated[coros_link_state_store.CorosLinkStateStore, Depends(get_coros_link_state_store)]
CorosSyncStateStoreDep = Annotated[coros_sync_state_store.CorosSyncStateStore, Depends(get_coros_sync_state_store)]
