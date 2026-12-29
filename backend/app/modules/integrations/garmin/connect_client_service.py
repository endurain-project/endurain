"""The Garmin Connect client of an account linked with its username and password."""

import os
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from typing import Any

import garminconnect
import requests

import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import modules.integrations.garmin.client_service as garmin_client_service
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.token_utils as garmin_token_utils


@contextmanager
def _translated_errors() -> Generator[None]:
    """Raise the module's errors in place of the ones garminconnect raises for a refusal.

    Raises:
        GarminAuthRejectedError: When garminconnect reports the credentials as rejected.
        GarminRateLimitedError: When garminconnect reports the account as rate limited.
    """
    try:
        yield
    except garminconnect.GarminConnectAuthenticationError as err:
        raise garmin_client_service.GarminAuthRejectedError(str(err)) from err
    except garminconnect.GarminConnectTooManyRequestsError as err:
        raise garmin_client_service.GarminRateLimitedError(str(err)) from err


def _lacks_hrv(answer: dict[str, Any] | None) -> bool:
    """Whether a day's ``get_sleep_data`` answer has a night without its average HRV."""
    if not answer or answer.get("avgOvernightHrv") is not None:
        return False
    return bool((answer.get("dailySleepDTO") or {}).get("id"))


def _with_hrv(answer: dict[str, Any], nights: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Return a day's sleep answer with the HRV the history has of its night."""
    night = nights.get(answer["dailySleepDTO"].get("calendarDate"), {})
    return {
        **answer,
        "avgOvernightHrv": night.get("lastNightAvg"),
        "hrvStatus": answer.get("hrvStatus") or night.get("status"),
    }


class ConnectClient:
    """A restored ``garminconnect.Garmin`` session, answering as a :class:`GarminClient` does.

    It also holds what only a username and password link has: the gear calls and the token's lifecycle.

    Attributes:
        garmin: The authenticated ``garminconnect.Garmin`` client.
    """

    def __init__(self, garmin: garminconnect.Garmin) -> None:
        """Wrap an authenticated client.

        Args:
            garmin: The authenticated ``garminconnect.Garmin`` client.
        """
        self.garmin = garmin

    def get_activities_by_date(self, start: date, end: date) -> list[dict[str, Any]]:
        """List the activities that started within a window.

        Args:
            start: First day of the window.
            end: Last day of the window, inclusive.

        Returns:
            The activity summaries; empty when Garmin Connect answers with none.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        with _translated_errors():
            return self.garmin.get_activities_by_date(str(start), str(end)) or []

    def download_original(self, activity_id: int, destination: str | os.PathLike[str]) -> None:
        """Download the archive of an activity's original file to disk, without holding it in memory.

        ``garminconnect`` returns a download as bytes, but passes its options on to ``requests``: the response hook
        writes the streamed body to disk and answers with an empty response in its place. The library still
        refreshes the token, tries a failed download again (which calls the hook, and so writes the file, anew) and
        reports refusals as for any other call.

        Args:
            activity_id: The Garmin Connect activity id.
            destination: The path to write the archive to.

        Raises:
            PayloadTooLargeError: When the archive passes the size cap of a ZIP; the rest of it is not read.
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        too_large: core_exceptions.PayloadTooLargeError | None = None

        def save(response: requests.Response, **_kwargs: object) -> requests.Response | None:
            """Write an archive to disk and answer with an empty response; leave any other answer to the library."""
            nonlocal too_large
            if response.status_code != requests.codes.ok:
                return None
            with response:
                try:
                    core_file_uploads.save_chunks_sync(
                        response.iter_content(garmin_constants.DOWNLOAD_CHUNK_BYTES),
                        destination,
                        kind=core_file_uploads.UploadKind.ZIP,
                    )
                except core_exceptions.PayloadTooLargeError as err:
                    # Kept for after the call: the library would report an error of the hook as a lost connection.
                    too_large = err
            saved = requests.Response()
            saved.status_code = response.status_code
            return saved

        with _translated_errors():
            self.garmin.download(
                f"{garmin_constants.ORIGINAL_FILE_PATH}/{activity_id}", stream=True, hooks={"response": save}
            )
        if too_large is not None:
            raise too_large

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
        with _translated_errors():
            return self.garmin.get_body_composition(str(start), str(end))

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
        with _translated_errors():
            return self.garmin.get_daily_steps(str(start), str(end))

    def get_sleep(self, start: date, end: date) -> Iterator[dict[str, Any]]:
        """Fetch the sleep of each day of a window, one call per day as garminconnect has no range call.

        Garmin Connect leaves the HRV out of the answer of an old night while its HRV history still has it, so the
        first night that has none has the history of the whole window read, which fills in what is missing.

        Args:
            start: First day of the window.
            end: Last day of the window, inclusive.

        Yields:
            The ``get_sleep_data`` answer of each day, in day order, as soon as it is complete.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        nights: dict[str, dict[str, Any]] | None = None
        day = start
        while day <= end:
            with _translated_errors():
                answer = self.garmin.get_sleep_data(day.isoformat())
                if _lacks_hrv(answer):
                    if nights is None:
                        history = self.garmin.get_hrv_data_range(str(start), str(end))
                        nights = garmin_client_service.hrv_by_day(history)
                    answer = _with_hrv(answer, nights)
            yield answer
            day += timedelta(days=1)

    def get_activity(self, activity_id: int) -> dict[str, Any]:
        """Fetch an activity's detail.

        Args:
            activity_id: The Garmin Connect activity id.

        Returns:
            The activity detail.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        with _translated_errors():
            return self.garmin.get_activity(str(activity_id))

    def get_activity_gear(self, activity_id: int) -> object:
        """Fetch the gear used on an activity.

        Args:
            activity_id: The Garmin Connect activity id.

        Returns:
            What Garmin Connect answered, which the caller checks for its shape.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        with _translated_errors():
            return self.garmin.get_activity_gear(activity_id)

    def get_device_last_used(self) -> dict[str, Any]:
        """Fetch the device the account last used.

        Returns:
            The device, whose ``userProfileNumber`` names the gear's owner.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        with _translated_errors():
            return self.garmin.get_device_last_used()

    def get_gear(self, user_profile_number: int) -> object:
        """Fetch the account's gear.

        Args:
            user_profile_number: The account's profile number, from :meth:`get_device_last_used`.

        Returns:
            What Garmin Connect answered, which the caller checks for its shape.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        with _translated_errors():
            return self.garmin.get_gear(str(user_profile_number))

    def token_expires_soon(self) -> bool:
        """Whether the client would refresh its token before its next call.

        Returns:
            True when the access token is within the client's refresh window.
        """
        return garmin_token_utils.expires_soon(self.garmin.client)

    def refresh_token(self) -> None:
        """Refresh the token with its refresh token, now.

        Raises:
            GarminAuthRejectedError: When there is no refresh token or Garmin Connect refuses it.
            GarminRateLimitedError: When Garmin Connect rate limits the refresh.
            GarminConnectConnectionError: When Garmin Connect could not answer the refresh.
        """
        with _translated_errors():
            garmin_token_utils.refresh(self.garmin.client)

    def storable_token_if_refreshed(self, stored_token: dict[str, Any]) -> dict[str, Any] | None:
        """Build the storable form of the client's token when the client has refreshed it.

        Args:
            stored_token: The token as stored when the client was restored.

        Returns:
            The token to store, or ``None`` when the client still holds the stored one.
        """
        return garmin_token_utils.refreshed_token(stored_token, self.garmin.client)
