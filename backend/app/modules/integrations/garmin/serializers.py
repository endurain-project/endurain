"""ORM-to-contract transformation for the Garmin Connect link.

``crud`` calls these at its edges so ORM rows never leave the persistence layer.
"""

import modules.integrations.garmin.contracts as garmin_contracts
import modules.integrations.garmin.models as garmin_models


def to_link(link: garmin_models.GarminLinks) -> garmin_contracts.GarminLink:
    """Transform a Garmin Connect link row into the shape the services read it as.

    Args:
        link: The link row.

    Returns:
        The link, its secrets still encrypted.
    """
    return garmin_contracts.GarminLink(token=link.token, sync_gear=link.sync_gear)
