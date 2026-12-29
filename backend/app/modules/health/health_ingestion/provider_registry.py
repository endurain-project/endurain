"""The seam that lets health sync from a provider without importing one.

A provider depends on health and *registers* itself here at startup, from the composition root of the API and of the
standalone worker; health depends on nothing but this registry. Adding a provider means adding a module, not editing
health.
"""

import modules.health.health_ingestion.contracts as health_ingestion_contracts

_providers: dict[str, health_ingestion_contracts.HealthProvider] = {}


def register(provider: health_ingestion_contracts.HealthProvider) -> None:
    """Register a provider health data is synced from.

    Args:
        provider: The provider. Re-registering a name replaces the previous entry.
    """
    _providers[provider.name] = provider


def registered() -> tuple[health_ingestion_contracts.HealthProvider, ...]:
    """Return every registered provider, in registration order.

    Returns:
        The registered providers.
    """
    return tuple(_providers.values())


def get(name: str) -> health_ingestion_contracts.HealthProvider | None:
    """Return the provider registered under a name.

    Args:
        name: The provider's name.

    Returns:
        The provider, or ``None`` when none is registered under that name.
    """
    return _providers.get(name)


def clear() -> None:
    """Drop every registration."""
    _providers.clear()
