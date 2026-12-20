"""The calls a Garmin sync makes to Garmin Connect, and the errors the module's services handle.

Each way of reaching Garmin Connect implements :class:`GarminClient` and raises these errors in place of its own, so a
sync handles a rejected credential and a rate limit the same way for every client.
"""

from datetime import date
from typing import Any, Protocol


class GarminAuthRejectedError(Exception):
    """Garmin Connect refused the stored credentials (expired/revoked token or API key)."""


class GarminRateLimitedError(Exception):
    """Garmin Connect answered 429."""


class GarminClient(Protocol):
    """An authenticated Garmin Connect client, as the activity and health syncs use it."""

    def get_activities_by_date(self, start: date, end: date) -> list[dict[str, Any]]:
        """List the activities that started within a window.

        Args:
            start: First day of the window.
            end: Last day of the window, inclusive.

        Returns:
            The activity summaries.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        ...

    def download_original(self, activity_id: int) -> bytes:
        """Download the archive of an activity's original file.

        Args:
            activity_id: The Garmin Connect activity id.

        Returns:
            The ZIP bytes.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        ...

    def get_body_composition(self, start: date, end: date) -> dict[str, Any]:
        """Fetch the body composition entries of a window.

        Args:
            start: First day of the window.
            end: Last day of the window, inclusive.

        Returns:
            The answer, whose ``dateWeightList`` holds the entries.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        ...

    def get_daily_steps(self, start: date, end: date) -> list[dict[str, Any]]:
        """Fetch the daily steps entries of a window.

        Args:
            start: First day of the window.
            end: Last day of the window, inclusive.

        Returns:
            The daily steps entries.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        ...

    def get_sleep(self, start: date, end: date) -> list[dict[str, Any]]:
        """Fetch the sleep of each day of a window.

        Args:
            start: First day of the window.
            end: Last day of the window, inclusive.

        Returns:
            The answers of the window's days, in the shape of garminconnect's ``get_sleep_data``:
            ``{"dailySleepDTO": {...}, ...}``. A day without sleep may have no answer, or one whose DTO fields are null.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        ...
