"""FastAPI dependencies for the activity-ingestion routes."""

from typing import Annotated

from fastapi import Depends, Query
from fastapi.exceptions import RequestValidationError

import core.dependencies as core_dependencies
import core.types as core_types
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_ingestion.import_undo_state_store as import_undo_state_store
import modules.auth.dependencies as auth_dependencies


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


def get_sending_app(principal: auth_dependencies.CurrentPrincipal) -> activity_contracts.SourceApp:
    """Return the app a request came from, as its credential tells it.

    Args:
        principal: The authenticated caller.

    Returns:
        The app, with no origin.
    """
    client = principal.client_app()
    return activity_contracts.SourceApp(client.app_id, client.app_name)


#: The app a request came from.
SendingApp = Annotated[activity_contracts.SourceApp, Depends(get_sending_app)]


def get_upload_app(
    sender: SendingApp,
    origin_app: Annotated[
        core_types.OriginApp | None,
        Query(
            description="Package name or bundle id of the app that recorded the activity, when the client relays it "
            "for another app, such as `com.sec.android.app.shealth`."
        ),
    ] = None,
    origin_name: Annotated[
        core_types.AppName | None,
        Query(description="Readable name of the app that recorded the activity. Only with `origin_app`."),
    ] = None,
) -> activity_contracts.SourceApp:
    """Return the app an upload came from, with the app it says it relayed the recording for.

    Args:
        sender: The app the request came from.
        origin_app: The ``origin_app`` query parameter.
        origin_name: The ``origin_name`` query parameter.

    Returns:
        The app and the origin.

    Raises:
        RequestValidationError: When a name comes without the app it names (422).
    """
    if origin_name is not None and origin_app is None:
        raise RequestValidationError(
            [{"type": "value_error", "loc": ("query", "origin_name"), "msg": "Accepted only with origin_app"}]
        )
    return activity_contracts.SourceApp(sender.app_id, sender.app_name, origin_app, origin_name)


#: The app an upload came from and the app it relayed the recording for.
UploadApp = Annotated[activity_contracts.SourceApp, Depends(get_upload_app)]
