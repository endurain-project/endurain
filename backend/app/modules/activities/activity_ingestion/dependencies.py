"""FastAPI dependencies for the activity-ingestion routes."""

from typing import Annotated

from fastapi import Depends

import core.dependencies as core_dependencies
import modules.activities.activity_ingestion.import_undo_state_store as import_undo_state_store


def get_import_undo_state_store(state: core_dependencies.PlatformState) -> import_undo_state_store.ImportUndoStateStore:
    """Return the bulk-import undo state store over the platform state provider.

    Args:
        state: The platform state provider.

    Returns:
        The undo state store.
    """
    return import_undo_state_store.ImportUndoStateStore(state)


#: The shared state of a queued undo of a bulk import.
ImportUndoStateStoreDep = Annotated[import_undo_state_store.ImportUndoStateStore, Depends(get_import_undo_state_store)]
