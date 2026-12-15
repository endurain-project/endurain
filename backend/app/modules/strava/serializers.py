"""ORM↔schema transformation for the Strava rows.

``crud`` calls these at its edges so ORM rows never leave the persistence layer.
"""

import modules.strava.models as strava_models
import modules.strava.schema as strava_schema


def to_integration_read(
    client: strava_models.StravaClients, link: strava_models.StravaLinks
) -> strava_schema.StravaIntegrationRead:
    """Combine a user's Strava application and link rows into their read schema.

    Args:
        client: The user's Strava application row.
        link: The user's Strava link row.

    Returns:
        The application and link as one schema.
    """
    return strava_schema.StravaIntegrationRead(
        client_id=client.client_id,
        client_secret=client.client_secret,
        client_version=client.version,
        access_token=link.access_token,
        refresh_token=link.refresh_token,
        token_expires_at=link.token_expires_at,
        revoked_at=link.revoked_at,
        sync_gear=link.sync_gear,
    )
