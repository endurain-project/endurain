"""The kinds of data source, the metrics they are ordered for, and the default order."""

from enum import StrEnum

import modules.auth.client_apps.constants as client_apps_constants

#: Key of the data sources in a profile archive, and of the ids their restore publishes.
PROFILE_ARCHIVE_KEY = "health_data_sources"


class DataSourceKind(StrEnum):
    """Who writes with a data source.

    Members:
        MANUAL: The user, in Endurain's own web or mobile app.
        PROVIDER: The sync of a provider, which the source names.
        CLIENT: Another app, or an API key.
    """

    MANUAL = "manual"
    PROVIDER = "provider"
    CLIENT = "client"


class HealthMetric(StrEnum):
    """The metrics whose sources a user orders."""

    STEPS = "steps"
    WEIGHT = "weight"
    WATER = "water"
    SLEEP = "sleep"


#: The order of the sources a user has not placed: the first one's record is the day's value.
DEFAULT_KIND_ORDER = (DataSourceKind.MANUAL, DataSourceKind.PROVIDER, DataSourceKind.CLIENT)

#: What a record's ``source`` looks like: ``manual``, ``client`` or a provider's name.
RECORD_SOURCE_PATTERN = r"^[a-z][a-z0-9_]{0,31}$"

#: The apps whose single records are what the user typed, so they belong to the ``manual`` source.
MANUAL_ENTRY_APP_IDS = frozenset({client_apps_constants.WEB_APP_ID, client_apps_constants.MOBILE_APP_ID})

#: The most ``client`` sources one user has. An origin is free text and a source cannot be deleted, so an app whose
#: origin changes would add them without end. It leaves room for the others within what one order may name.
MAX_CLIENT_SOURCES_PER_USER = 40
