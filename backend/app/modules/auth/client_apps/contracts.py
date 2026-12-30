"""The type of an app id a client sends."""

from typing import Annotated

from pydantic import Field, StrictStr

import modules.auth.client_apps.constants as client_apps_constants

#: The reverse-domain name of an app, in lower case.
AppId = Annotated[
    StrictStr,
    Field(max_length=client_apps_constants.APP_ID_MAX_LENGTH, pattern=client_apps_constants.APP_ID_PATTERN),
]
