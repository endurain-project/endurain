"""The kinds of data source, the metrics they are ordered for, and the default order."""

from enum import StrEnum

#: Key of the data sources in a profile archive, and of the ids their restore publishes.
PROFILE_ARCHIVE_KEY = "health_data_sources"


class DataSourceKind(StrEnum):
    """Who writes with a data source.

    Members:
        MANUAL: The web or mobile app, signed in with a session.
        GARMIN: The Garmin Connect sync.
        CLIENT: An API key.
    """

    MANUAL = "manual"
    GARMIN = "garmin"
    CLIENT = "client"


class HealthMetric(StrEnum):
    """The metrics whose sources a user orders."""

    STEPS = "steps"
    WEIGHT = "weight"
    WATER = "water"
    SLEEP = "sleep"


#: The order of the sources a user has not placed: the first one's record is the day's value.
DEFAULT_KIND_ORDER = (DataSourceKind.MANUAL, DataSourceKind.GARMIN, DataSourceKind.CLIENT)
