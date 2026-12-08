"""Process-local store of the block clean-ups that composition installs for the followers namespace."""

import modules.followers.contributors as followers_contributors

_cleaners: followers_contributors.BlockCleaners | None = None


def register(cleaners: followers_contributors.BlockCleaners) -> None:
    """Install or replace the block clean-ups.

    Args:
        cleaners: The clean-ups a new block runs.
    """
    global _cleaners
    _cleaners = cleaners


def cleaners() -> followers_contributors.BlockCleaners:
    """Return the installed block clean-ups.

    Returns:
        The clean-ups a new block runs.

    Raises:
        RuntimeError: If composition has not installed them, so a missing registration
            fails the block instead of leaving the two users' interactions behind.
    """
    if _cleaners is None:
        raise RuntimeError(
            "The followers block cleaners are not installed; call module_registry.configure_followers_contributors()"
        )
    return _cleaners


def clear() -> None:
    """Remove the installed clean-ups."""
    global _cleaners
    _cleaners = None
