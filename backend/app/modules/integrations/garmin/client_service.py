"""The calls a Garmin sync makes to Garmin Connect, and the errors the module's services handle.

Each way of reaching Garmin Connect implements :class:`GarminClient` and raises these errors in place of its own, so a
sync handles a rejected credential and a rate limit the same way for every client.
"""

import os
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any, Protocol


class GarminAuthRejectedError(Exception):
    """Garmin Connect refused the stored credentials (expired/revoked token or API key)."""


class GarminRateLimitedError(Exception):
    """Garmin Connect answered 429."""


def hrv_by_day(answer: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Index the nights of Garmin Connect's HRV history by their day.

    Args:
        answer: What ``hrv-service/hrv/daily`` answered for a window; ``None`` for a window without HRV.

    Returns:
        The summary of each night, whose ``lastNightAvg`` is its average in milliseconds, by calendar date.
    """
    return {night["calendarDate"]: night for night in (answer or {}).get("hrvSummaries") or []}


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

    def download_original(self, activity_id: int, destination: str | os.PathLike[str]) -> None:
        """Download the archive of an activity's original file to disk, without holding it in memory.

        Args:
            activity_id: The Garmin Connect activity id.
            destination: The path to write the archive to.

        Raises:
            PayloadTooLargeError: When the archive passes the size cap of a ZIP; the rest of it is not read.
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

    def get_sleep(self, start: date, end: date) -> Iterable[dict[str, Any]]:
        """Fetch the sleep of each day of a window.

        A client that asks for each day on its own hands a day over before it asks for the next one, so the caller can
        store what was fetched before a call that fails.

        Args:
            start: First day of the window.
            end: Last day of the window, inclusive.

        Returns:
            The answers of the window's days, in the shape of garminconnect's ``get_sleep_data``:
            ``{"dailySleepDTO": {...}, ...}``. Its ``avgOvernightHrv`` and ``hrvStatus`` are missing or ``None`` for a
            night Garmin Connect has no HRV of. A day without sleep may have no answer, or one whose DTO fields are
            null.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        ...
