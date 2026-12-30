"""The Garmin Connect client of an account linked with a personal API key."""

import contextlib
import os
from datetime import date
from types import TracebackType
from typing import Any, Self

import httpx2

import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import modules.integrations.garmin.client_service as garmin_client_service
import modules.integrations.garmin.constants as garmin_constants

# What the key exchange answers for a key Garmin Connect refuses; it answers a deleted key with 404.
_REJECTED_STATUSES = frozenset({400, 401, 403, 404})
# What a data call answers for an access token that expired, or that Garmin Connect refuses for another reason.
_TOKEN_EXPIRED_STATUSES = frozenset({401, 403})
_TOO_MANY_REQUESTS = 429


class PersonalApiClient:
    """Garmin Connect's Personal API, answering as a :class:`GarminClient` does.

    The key is exchanged for a 24 hour bearer token before the first call, and again when a call is refused as the token
    expired. Only the exchange refusing the key counts as a revoked key; a call refused again with a freshly issued
    token is an upstream error and leaves the account linked. Neither the key nor the token appears in an error
    message or a log line, and an error message never repeats a response body, which could echo them.
    """

    def __init__(self, api_key: str, is_cn: bool) -> None:
        """Build a client; nothing is sent until the first call.

        Args:
            api_key: The personal API key.
            is_cn: Whether the account is on garmin.cn rather than garmin.com.
        """
        self._api_key = api_key
        self._host = garmin_constants.PERSONAL_API_HOST_CN if is_cn else garmin_constants.PERSONAL_API_HOST
        self._token: str | None = None
        self._http = httpx2.Client(timeout=garmin_constants.PERSONAL_API_HTTP_TIMEOUT_SECONDS)

    def __enter__(self) -> Self:
        """Enter the context in which the client's connections are open.

        Returns:
            The client.
        """
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the client's connections."""
        self.close()

    def close(self) -> None:
        """Close the client's connections."""
        self._http.close()

    def exchange_key(self) -> None:
        """Exchange the key for an access token and keep the token in memory.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the key.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
            UpstreamError: When Garmin Connect accepts the key but answers with no token.
            HTTPStatusError: When Garmin Connect answers any other error status.
        """
        response = self._http.post(
            f"{self._host}{garmin_constants.PERSONAL_API_KEY_EXCHANGE_PATH}",
            headers={"Authorization": f"ApiKey {self._api_key}", "Accept": "*/*"},
        )
        if response.status_code in _REJECTED_STATUSES:
            raise garmin_client_service.GarminAuthRejectedError("Garmin Connect refused the personal API key")
        if response.status_code == _TOO_MANY_REQUESTS:
            raise garmin_client_service.GarminRateLimitedError("Garmin Connect rate limited the personal API key")
        response.raise_for_status()
        token = response.text.strip()
        if not token:
            # The key was accepted, so this is a fault of Garmin Connect and not a refusal: the key is kept.
            raise core_exceptions.UpstreamError("Garmin Connect answered the personal API key with no access token")
        self._token = token

    def _send(self, path: str, params: dict[str, Any] | None, accept: str, stream: bool) -> httpx2.Response:
        """Send one GET with the current token, exchanging the key first when there is none.

        A streamed answer that is not a success is closed at once, as nothing reads its body.

        Args:
            path: The path under the host.
            params: The query parameters.
            accept: The ``Accept`` header.
            stream: Whether to leave the body of a successful answer for the caller to read and close.

        Returns:
            The response, whatever its status.
        """
        if self._token is None:
            self.exchange_key()
        url, headers = f"{self._host}{path}", {"Authorization": f"Bearer {self._token}", "Accept": accept}
        if not stream:
            return self._http.get(url, params=params, headers=headers)
        response = self._http.send(self._http.build_request("GET", url, params=params, headers=headers), stream=True)
        if not response.is_success:
            response.close()
        return response

    def _get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        accept: str = "application/json",
        *,
        stream: bool = False,
    ) -> httpx2.Response:
        """Send a GET, exchanging the key once more when the token was refused.

        A call refused again with the token the exchange just issued is not a revoked key, as the exchange accepted
        it: it fails as an upstream error, without the token or the response body.

        Args:
            path: The path under the host.
            params: The query parameters.
            accept: The ``Accept`` header.
            stream: Whether to leave the body for the caller to read and close.

        Returns:
            The successful response.

        Raises:
            GarminAuthRejectedError: When the exchange refuses the key.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
            UpstreamError: When Garmin Connect refuses the call again with the newly issued token.
            HTTPStatusError: When Garmin Connect answers any other error status.
        """
        response = self._send(path, params, accept, stream)
        if response.status_code in _TOKEN_EXPIRED_STATUSES:
            # The token lasts 24 hours, so a long run can outlive it.
            self.exchange_key()
            response = self._send(path, params, accept, stream)
            if response.status_code in _TOKEN_EXPIRED_STATUSES:
                raise core_exceptions.UpstreamError(
                    "Garmin Connect refused a call made with a newly issued access token"
                )
        if response.status_code == _TOO_MANY_REQUESTS:
            raise garmin_client_service.GarminRateLimitedError("Garmin Connect rate limited the personal API key")
        response.raise_for_status()
        return response

    def _get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """Send a GET and read the JSON body.

        Args:
            path: The path under the host.
            params: The query parameters.

        Returns:
            The decoded body, or ``None`` when it is empty.
        """
        response = self._get(path, params)
        return response.json() if response.content else None

    def get_activities_by_date(self, start: date, end: date) -> list[dict[str, Any]]:
        """List the activities that started within a window, oldest first, parents only.

        Pages are asked for until one is empty: a short page does not end the list, as the server's page cap is not
        documented, and the next page starts after the activities the last one held, so a page capped below
        ``PERSONAL_API_PAGE_SIZE`` skips none.

        Args:
            start: First day of the window.
            end: Last day of the window, inclusive.

        Returns:
            The activity summaries.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
            UpstreamError: When a page repeats the one before it, as a server that ignores the offset would.
        """
        activities: list[dict[str, Any]] = []
        previous: list[dict[str, Any]] | None = None
        offset = 0
        while True:
            page = self._get_json(
                "/activitylist-service/activities/search/activities",
                {
                    "startDate": start.isoformat(),
                    "endDate": end.isoformat(),
                    "sortOrder": "asc",
                    "excludeChildren": "true",
                    "limit": garmin_constants.PERSONAL_API_PAGE_SIZE,
                    "start": offset,
                },
            )
            if not page:
                return activities
            if page == previous:
                raise core_exceptions.UpstreamError("Garmin Connect answered the same page of activities twice")
            activities.extend(page)
            previous = page
            offset += len(page)

    def download_original(self, activity_id: int, destination: str | os.PathLike[str]) -> None:
        """Download the archive of an activity's original file to disk, without holding it in memory.

        Args:
            activity_id: The Garmin Connect activity id.
            destination: The path to write the archive to.

        Raises:
            PayloadTooLargeError: When the archive passes the size cap of a ZIP; the rest of it is not read.
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
            UpstreamError: When Garmin Connect answers with an empty archive.
        """
        response = self._get(
            f"{garmin_constants.ORIGINAL_FILE_PATH}/{activity_id}", accept="application/x-zip-compressed", stream=True
        )
        with contextlib.closing(response):
            written = core_file_uploads.save_chunks_sync(
                response.iter_bytes(garmin_constants.DOWNLOAD_CHUNK_BYTES),
                destination,
                kind=core_file_uploads.UploadKind.ZIP,
            )
        if not written:
            raise core_exceptions.UpstreamError(f"Garmin Connect returned an empty archive for activity {activity_id}")

    def get_body_composition(self, start: date, end: date) -> dict[str, Any]:
        """Fetch the body composition entries of a window.

        Args:
            start: First day of the window.
            end: Last day of the window, inclusive.

        Returns:
            The answer, whose ``dateWeightList`` holds the entries of every day.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        data = self._get_json(
            f"/weight-service/weight/range/{start.isoformat()}/{end.isoformat()}", {"includeAll": "true"}
        )
        summaries = (data or {}).get("dailyWeightSummaries") or []
        return {"dateWeightList": [metric for summary in summaries for metric in summary.get("allWeightMetrics") or []]}

    def get_daily_steps(self, start: date, end: date) -> list[dict[str, Any]]:
        """Fetch the daily steps entries of a window, which Garmin Connect limits to 28 days.

        Args:
            start: First day of the window.
            end: Last day of the window, inclusive.

        Returns:
            The daily steps entries.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        return self._get_json(f"/usersummary-service/stats/steps/daily/{start.isoformat()}/{end.isoformat()}")

    def get_sleep(self, start: date, end: date) -> list[dict[str, Any]]:
        """Fetch the sleep of each day of a window, which Garmin Connect limits to 31 days.

        A sleep summary carries no resting heart rate or HRV, so when the window has a night they are read
        from the window's daily summaries and HRV summaries and set on the night of the same calendar date.

        Args:
            start: First day of the window.
            end: Last day of the window, inclusive.

        Returns:
            One answer per sleep summary Garmin Connect sent, as
            ``{"dailySleepDTO": {...}, "restingHeartRate": ..., "hrvStatus": ..., "avgOvernightHrv": ...}``; a value
            is ``None`` when Garmin Connect sent none for the night's date.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the credentials.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        window = {"startDate": start.isoformat(), "endDate": end.isoformat()}
        summaries = self._get_json("/sleep-service/sleep/dailySleepSummariesByDate", window) or []
        if not summaries:
            return []
        days = (self._get_json("/usersummary-service/v2/dailysummaries", window) or {}).get("data") or []
        resting_heart_rates = {
            day.get("calendarDate"): (day.get("heartRate") or {}).get("restingValue") for day in days
        }
        nights = garmin_client_service.hrv_by_day(
            self._get_json(f"/hrv-service/hrv/daily/{start.isoformat()}/{end.isoformat()}")
        )
        return [
            {
                "dailySleepDTO": summary,
                "restingHeartRate": resting_heart_rates.get(summary.get("calendarDate")),
                "hrvStatus": nights.get(summary.get("calendarDate"), {}).get("status"),
                "avgOvernightHrv": nights.get(summary.get("calendarDate"), {}).get("lastNightAvg"),
            }
            for summary in summaries
        ]
