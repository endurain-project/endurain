"""ORM↔schema transformation for the Garmin Connect link.

``crud`` calls these at its edges so ORM rows never leave the persistence layer.
"""

import modules.garmin.models as garmin_models
import modules.garmin.schema as garmin_schema


def to_link_read(link: garmin_models.GarminLinks) -> garmin_schema.GarminLinkRead:
    """Transform a Garmin Connect link row into its read schema.

    Args:
        link: The link row.

    Returns:
        The link as a schema.
    """
    return garmin_schema.GarminLinkRead(token=link.token, sync_gear=link.sync_gear)
