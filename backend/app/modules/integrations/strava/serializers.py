"""ORM-to-contract transformation for the Strava rows.

``crud`` calls these at its edges so ORM rows never leave the persistence layer.
"""

import modules.integrations.strava.contracts as strava_contracts
import modules.integrations.strava.models as strava_models


def to_integration(
    client: strava_models.StravaClients, link: strava_models.StravaLinks
) -> strava_contracts.StravaIntegration:
    """Combine a user's Strava application and link rows into the shape the services read them as.

    Args:
        client: The user's Strava application row.
        link: The user's Strava link row.

    Returns:
        The application and link as one shape.
    """
    return strava_contracts.StravaIntegration(
        client_id=client.client_id,
        client_secret=client.client_secret,
        access_token=link.access_token,
        refresh_token=link.refresh_token,
        token_expires_at=link.token_expires_at,
        revoked_at=link.revoked_at,
        sync_gear=link.sync_gear,
    )
