"""The username-and-password Garmin Connect client: the calls it makes, the errors it translates, its token."""

import base64
import io
import json
import os
import time
from datetime import date

import garminconnect
import pytest
import requests

import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import modules.integrations.garmin.client_service as garmin_client_service
import modules.integrations.garmin.connect_client_service as garmin_connect_client_service
import modules.integrations.garmin.token_utils as garmin_token_utils
from tests._factories import garmin as garmin_factories

_START = date(2026, 9, 29)
_END = date(2026, 10, 1)

_AUTH = garminconnect.GarminConnectAuthenticationError("401")
_RATE_LIMIT = garminconnect.GarminConnectTooManyRequestsError("429")


@pytest.fixture
def connect(account) -> garmin_connect_client_service.ConnectClient:
    """A client over a restored Garmin Connect session holding the account's tokens."""
    garmin = garmin_factories.FakeGarmin(account)
    garmin.client.di_token = "access-1"
    garmin.client.di_refresh_token = "refresh-1"
    garmin.client.di_client_id = "client-1"
    return garmin_connect_client_service.ConnectClient(garmin)


# Each call of the client with the garminconnect method it makes.
_CALLS = {
    "get_activities_by_date": lambda client: client.get_activities_by_date(_START, _END),
    "download": lambda client: client.download_original(7, os.devnull),
    "get_body_composition": lambda client: client.get_body_composition(_START, _END),
    "get_daily_steps": lambda client: client.get_daily_steps(_START, _END),
    "get_sleep_data": lambda client: list(client.get_sleep(_START, _END)),
    "get_hrv_data_range": lambda client: list(client.get_sleep(_START, _END)),
    "get_activity": lambda client: client.get_activity(7),
    "get_activity_gear": lambda client: client.get_activity_gear(7),
    "get_device_last_used": lambda client: client.get_device_last_used(),
    "get_gear": lambda client: client.get_gear(42),
}


class TestCalls:
    def test_a_window_is_asked_for_as_iso_days(self, account, connect):
        connect.get_activities_by_date(_START, _END)
        connect.get_body_composition(_START, _END)
        connect.get_daily_steps(_START, _END)

        assert account.called("get_activities_by_date") == [(("2026-09-29", "2026-10-01"),)]
        assert account.called("get_body_composition") == [(("2026-09-29", "2026-10-01"),)]
        assert account.called("get_daily_steps") == [(("2026-09-29", "2026-10-01"),)]

    def test_sleep_is_asked_for_one_day_at_a_time_and_every_answer_returned(self, account, connect):
        account.sleep["2026-09-30"] = garmin_factories.sleep_payload("2026-09-30")

        answers = list(connect.get_sleep(_START, _END))

        assert account.called("get_sleep_data") == [("2026-09-29",), ("2026-09-30",), ("2026-10-01",)]
        assert [bool(answer["dailySleepDTO"]["id"]) for answer in answers] == [False, True, False]

    def test_a_night_without_hrv_takes_it_from_the_history_and_keeps_what_it_has(self, account, connect):
        account.sleep["2026-09-29"] = {
            **garmin_factories.sleep_payload("2026-09-29"),
            "avgOvernightHrv": 43.0,
            "hrvStatus": "BALANCED",
        }
        account.sleep["2026-09-30"] = garmin_factories.sleep_payload("2026-09-30")
        account.hrv = [
            {"calendarDate": "2026-09-29", "lastNightAvg": 99, "status": "LOW"},
            {"calendarDate": "2026-09-30", "lastNightAvg": 51, "status": "UNBALANCED"},
            {"calendarDate": "2026-10-01", "lastNightAvg": 52, "status": "BALANCED"},
        ]

        answers = list(connect.get_sleep(_START, _END))

        assert [(answer.get("avgOvernightHrv"), answer.get("hrvStatus")) for answer in answers] == [
            (43.0, "BALANCED"),
            (51, "UNBALANCED"),
            (None, None),
        ]
        assert account.called("get_hrv_data_range") == [(("2026-09-29", "2026-10-01"),)]

    def test_a_night_without_hrv_in_the_history_either_stays_without(self, account, connect):
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload("2026-09-29")

        [night, *_] = connect.get_sleep(_START, _END)

        assert (night.get("avgOvernightHrv"), night.get("hrvStatus")) == (None, None)

    def test_the_hrv_history_is_not_read_when_no_night_needs_it(self, account, connect):
        account.sleep["2026-09-29"] = {**garmin_factories.sleep_payload("2026-09-29"), "avgOvernightHrv": 43.0}

        list(connect.get_sleep(_START, _END))

        assert account.called("get_hrv_data_range") == []

    def test_a_day_is_handed_over_before_the_next_one_is_asked_for(self, account, connect):
        next(iter(connect.get_sleep(_START, _END)))

        assert account.called("get_sleep_data") == [("2026-09-29",)]

    def test_the_hrv_history_is_read_once_for_all_the_nights_that_need_it(self, account, connect):
        for day in ("2026-09-29", "2026-09-30"):
            account.sleep[day] = garmin_factories.sleep_payload(day)

        list(connect.get_sleep(_START, _END))

        assert account.called("get_hrv_data_range") == [(("2026-09-29", "2026-10-01"),)]

    def test_no_activities_listed_is_an_empty_list(self, account, connect):
        account.activities = None

        assert connect.get_activities_by_date(_START, _END) == []

    def test_the_original_file_is_downloaded(self, account, connect, tmp_path):
        account.archives[7] = b"zip"

        connect.download_original(7, tmp_path / "7.zip")

        assert (tmp_path / "7.zip").read_bytes() == b"zip"
        assert account.called("download") == [(7,)]


class _Body(io.RawIOBase):
    """A response body of ``size`` bytes that counts what was read of it."""

    def __init__(self, size: int) -> None:
        self.left, self.given = size, 0

    def read(self, size: int = -1) -> bytes:
        taken = self.left if size < 0 else min(size, self.left)
        self.left -= taken
        self.given += taken
        return b"x" * taken


class TestDownloadThroughTheLibrary:
    """The download over the real ``garminconnect`` client, with only the network replaced."""

    @pytest.fixture
    def answers(self, monkeypatch) -> list[tuple[int, io.RawIOBase | io.BytesIO | Exception]]:
        """What Garmin Connect answers each request, in order: a status with a body, or a network error."""
        script: list[tuple[int, io.RawIOBase | io.BytesIO | Exception]] = []

        def send(_adapter, request, **_kwargs):
            status, body = script.pop(0)
            if isinstance(body, Exception):
                raise body
            response = requests.Response()
            response.status_code, response.raw, response.request, response.url = status, body, request, request.url
            return response

        monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
        return script

    @pytest.fixture
    def client(self) -> garmin_connect_client_service.ConnectClient:
        garmin = garminconnect.Garmin(retry_min_wait=0.001, retry_max_wait=0.001)
        expires = int(time.time()) + 86400
        claims = base64.urlsafe_b64encode(json.dumps({"exp": expires}).encode()).decode().rstrip("=")
        garmin.client.loads(
            json.dumps({"di_token": f"e30.{claims}.sig", "di_refresh_token": "refresh", "di_client_id": "client"})
        )
        return garmin_connect_client_service.ConnectClient(garmin)

    def test_a_download_that_fails_for_a_moment_is_tried_again(self, answers, client, tmp_path):
        answers += [(503, io.BytesIO(b"")), (0, requests.ConnectionError("reset")), (200, io.BytesIO(b"zip"))]

        client.download_original(7, tmp_path / "7.zip")

        assert (tmp_path / "7.zip").read_bytes() == b"zip"

    def test_a_file_past_the_cap_is_refused_before_it_is_read_whole(self, answers, client, tmp_path, monkeypatch):
        monkeypatch.setattr(core_file_uploads, "max_bytes_for", lambda _kind: 2 * 1024 * 1024)
        body = _Body(200 * 1024 * 1024)
        answers.append((200, body))

        with pytest.raises(core_exceptions.PayloadTooLargeError):
            client.download_original(7, tmp_path / "7.zip")

        assert body.given <= 4 * 1024 * 1024
        assert list(tmp_path.iterdir()) == []

    def test_a_rate_limit_is_translated(self, answers, client, tmp_path):
        answers.append((429, io.BytesIO(b"{}")))

        with pytest.raises(garmin_client_service.GarminRateLimitedError):
            client.download_original(7, tmp_path / "7.zip")


class TestErrors:
    @pytest.fixture(autouse=True)
    def _night_without_hrv(self, account):
        """A night that makes the sleep call read the HRV history too."""
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload("2026-09-29")

    @pytest.mark.parametrize("method", _CALLS)
    def test_a_rejected_token_is_translated(self, account, connect, method):
        account.fail(method, _AUTH)

        with pytest.raises(garmin_client_service.GarminAuthRejectedError) as raised:
            _CALLS[method](connect)

        assert raised.value.__cause__ is _AUTH

    @pytest.mark.parametrize("method", _CALLS)
    def test_a_rate_limit_is_translated(self, account, connect, method):
        account.fail(method, _RATE_LIMIT)

        with pytest.raises(garmin_client_service.GarminRateLimitedError) as raised:
            _CALLS[method](connect)

        assert raised.value.__cause__ is _RATE_LIMIT

    @pytest.mark.parametrize("method", _CALLS)
    def test_any_other_error_is_not_translated(self, account, connect, method):
        account.fail(method, RuntimeError("garmin 500"))

        with pytest.raises(RuntimeError, match="garmin 500"):
            _CALLS[method](connect)


class TestToken:
    def test_a_token_in_its_refresh_window_is_reported(self, account, connect):
        assert connect.token_expires_soon() is False

        account.expiring_tokens.add("access-1")

        assert connect.token_expires_soon() is True

    def test_a_refresh_replaces_the_tokens(self, account, connect):
        connect.refresh_token()

        assert connect.garmin.client.di_token == "access-refreshed-1"

    def test_a_refused_refresh_is_translated(self, account, connect):
        account.refresh_error = _AUTH

        with pytest.raises(garmin_client_service.GarminAuthRejectedError) as raised:
            connect.refresh_token()

        assert raised.value.__cause__ is _AUTH

    def test_the_stored_token_is_returned_only_once_the_client_refreshed(self, account, connect):
        stored = garmin_token_utils.serialize_garmin_token(connect.garmin.client)

        assert connect.storable_token_if_refreshed(stored) is None

        connect.refresh_token()
        refreshed = connect.storable_token_if_refreshed(stored)

        assert refreshed is not None
        assert json.loads(garmin_token_utils.deserialize_garmin_token(refreshed)) == {
            "di_token": "access-refreshed-1",
            "di_refresh_token": "refresh-refreshed-1",
            "di_client_id": "client-1",
        }


class TestRefreshOutcomes:
    """What the real garminconnect client reports when Garmin Connect answers a token refresh with a failure."""

    @staticmethod
    def _client(monkeypatch, status: int) -> garmin_connect_client_service.ConnectClient:
        """Build a client over the real library whose token endpoint answers ``status``."""
        garmin = garminconnect.Garmin()
        garmin.client.di_token = "access-1"
        garmin.client.di_refresh_token = "refresh-1"
        garmin.client.di_client_id = "client-1"
        answer = requests.Response()
        answer.status_code = status
        monkeypatch.setattr(garmin.client, "_di_token_post", lambda *_args: answer)
        return garmin_connect_client_service.ConnectClient(garmin)

    @pytest.mark.parametrize("status", [400, 401])
    def test_a_refused_refresh_token_is_a_rejection(self, monkeypatch, status):
        with pytest.raises(garmin_client_service.GarminAuthRejectedError):
            self._client(monkeypatch, status).refresh_token()

    def test_a_rate_limited_refresh_is_a_rate_limit(self, monkeypatch):
        with pytest.raises(garmin_client_service.GarminRateLimitedError):
            self._client(monkeypatch, 429).refresh_token()

    @pytest.mark.parametrize("status", [403, 500, 503])
    def test_any_other_failure_is_not_a_rejection(self, monkeypatch, status):
        with pytest.raises(garminconnect.GarminConnectConnectionError):
            self._client(monkeypatch, status).refresh_token()

    def test_a_client_without_a_refresh_token_is_rejected(self, monkeypatch):
        client = self._client(monkeypatch, 200)
        client.garmin.client.di_refresh_token = None

        with pytest.raises(garmin_client_service.GarminAuthRejectedError):
            client.refresh_token()
