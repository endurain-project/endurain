"""The personal API key Garmin Connect client: its key exchange, its calls, its errors and its secrecy."""

import logging
import os
from datetime import date
from typing import Any

import httpx2
import pytest

import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import modules.integrations.garmin.client_service as garmin_client_service
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.personal_api_client_service as garmin_personal_api_client_service
from tests._factories import garmin as garmin_factories

_START = date(2026, 9, 29)
_END = date(2026, 10, 1)
_KEY = "key-secret-7f3a"
_TOKEN = "token-secret-9c1d"
_ACTIVITIES_PATH = "/activitylist-service/activities/search/activities"


def _token(text: str = _TOKEN) -> httpx2.Response:
    return httpx2.Response(200, text=text)


def _json(body: Any, status: int = 200) -> httpx2.Response:
    return httpx2.Response(status, json=body)


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> garmin_factories.PersonalApiNetwork:
    return garmin_factories.PersonalApiNetwork().install(monkeypatch)


@pytest.fixture
def client() -> garmin_personal_api_client_service.PersonalApiClient:
    return garmin_personal_api_client_service.PersonalApiClient(_KEY, is_cn=False)


def test_the_client_is_a_garmin_client(client):
    garmin_client: garmin_client_service.GarminClient = client

    assert garmin_client is client


def test_the_http_client_is_built_with_the_timeout(monkeypatch):
    built: list[dict[str, Any]] = []
    real_init = httpx2.Client.__init__

    def recording_init(self, *args, **kwargs):
        built.append(kwargs)
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx2.Client, "__init__", recording_init)

    garmin_personal_api_client_service.PersonalApiClient(_KEY, is_cn=False).close()

    assert built == [{"timeout": garmin_constants.PERSONAL_API_HTTP_TIMEOUT_SECONDS}]


def test_the_context_manager_closes_the_http_client():
    with garmin_personal_api_client_service.PersonalApiClient(_KEY, is_cn=False) as personal:
        http = personal._http

    assert http.is_closed


class TestKeyExchange:
    def test_the_key_is_sent_as_an_api_key_and_the_text_body_is_the_token(self, network, client):
        network.exchanges = [_token(f"  {_TOKEN}\n")]
        network.gets = [_json([])]

        client.get_daily_steps(_START, _END)

        exchange = network.calls("POST")[0]
        assert (
            exchange["url"] == f"{garmin_constants.PERSONAL_API_HOST}{garmin_constants.PERSONAL_API_KEY_EXCHANGE_PATH}"
        )
        assert exchange["headers"] == {"Authorization": f"ApiKey {_KEY}", "Accept": "*/*"}
        assert network.calls("GET")[0]["headers"]["Authorization"] == f"Bearer {_TOKEN}"

    def test_a_china_account_uses_the_china_host(self, network):
        network.exchanges = [_token()]
        network.gets = [_json([])]

        garmin_personal_api_client_service.PersonalApiClient(_KEY, is_cn=True).get_daily_steps(_START, _END)

        assert network.calls("POST")[0]["url"].startswith(garmin_constants.PERSONAL_API_HOST_CN)
        assert network.calls("GET")[0]["url"].startswith(garmin_constants.PERSONAL_API_HOST_CN)

    def test_the_key_is_exchanged_once_for_many_calls(self, network, client):
        network.exchanges = [_token()]
        network.gets = [_json([]), _json([])]

        client.get_daily_steps(_START, _END)
        client.get_daily_steps(_START, _END)

        assert len(network.calls("POST")) == 1

    # Garmin Connect answers a deleted key with 404
    @pytest.mark.parametrize("status", [400, 401, 403, 404])
    def test_a_refused_key_is_rejected(self, network, client, status):
        network.exchanges = [httpx2.Response(status)]

        with pytest.raises(garmin_client_service.GarminAuthRejectedError):
            client.get_daily_steps(_START, _END)

        assert network.calls("GET") == []

    def test_a_rate_limited_exchange_is_rate_limited(self, network, client):
        network.exchanges = [httpx2.Response(429)]

        with pytest.raises(garmin_client_service.GarminRateLimitedError):
            client.exchange_key()

    def test_another_error_status_raises_the_http_error(self, network, client):
        network.exchanges = [httpx2.Response(500)]

        with pytest.raises(httpx2.HTTPStatusError):
            client.exchange_key()

    def test_an_accepted_key_with_no_token_is_a_fault_not_a_refusal(self, network, client):
        network.exchanges = [_token("  \n")]

        with pytest.raises(core_exceptions.UpstreamError):
            client.exchange_key()

    def test_a_transport_failure_is_not_translated(self, network, client):
        network.exchanges = [httpx2.ConnectTimeout("timed out")]

        with pytest.raises(httpx2.ConnectTimeout):
            client.exchange_key()


class TestGetErrors:
    def test_a_refused_token_is_exchanged_again_and_the_call_retried_once(self, network, client):
        network.exchanges = [_token("old-token"), _token("new-token")]
        network.gets = [httpx2.Response(401), _json([{"calendarDate": "2026-09-29"}])]

        steps = client.get_daily_steps(_START, _END)

        assert steps == [{"calendarDate": "2026-09-29"}]
        assert [request["headers"]["Authorization"] for request in network.calls("GET")] == [
            "Bearer old-token",
            "Bearer new-token",
        ]

    @pytest.mark.parametrize("second", [401, 403])
    def test_a_call_refused_again_with_a_fresh_token_is_an_upstream_error_not_a_revoked_key(
        self, network, client, second
    ):
        # Only the exchange refusing the key counts as a revoked key: the exchange accepted it twice here.
        network.exchanges = [_token(), _token()]
        network.gets = [httpx2.Response(403), httpx2.Response(second)]

        with pytest.raises(core_exceptions.UpstreamError) as raised:
            client.get_daily_steps(_START, _END)

        assert not isinstance(raised.value, garmin_client_service.GarminAuthRejectedError)
        assert len(network.calls("POST")) == 2
        assert len(network.calls("GET")) == 2

    @pytest.mark.parametrize("status", [401, 404])
    def test_a_key_refused_on_the_second_exchange_is_rejected(self, network, client, status):
        network.exchanges = [_token(), httpx2.Response(status)]
        network.gets = [httpx2.Response(401)]

        with pytest.raises(garmin_client_service.GarminAuthRejectedError):
            client.get_daily_steps(_START, _END)

        assert len(network.calls("GET")) == 1

    def test_a_rate_limited_call_is_rate_limited(self, network, client):
        network.exchanges = [_token()]
        network.gets = [httpx2.Response(429)]

        with pytest.raises(garmin_client_service.GarminRateLimitedError):
            client.get_daily_steps(_START, _END)

    def test_a_server_error_raises_the_http_error(self, network, client):
        network.exchanges = [_token()]
        network.gets = [httpx2.Response(500)]

        with pytest.raises(httpx2.HTTPStatusError):
            client.get_daily_steps(_START, _END)

    def test_a_transport_failure_is_not_translated(self, network, client):
        network.exchanges = [_token()]
        network.gets = [httpx2.ReadTimeout("timed out")]

        with pytest.raises(httpx2.ReadTimeout):
            client.get_daily_steps(_START, _END)


class TestActivities:
    def test_pages_are_asked_for_until_an_empty_one_and_joined(self, network, client):
        network.exchanges = [_token()]
        network.gets = [_json([{"activityId": n} for n in range(99)]), _json([{"activityId": 99}]), _json([])]

        activities = client.get_activities_by_date(_START, _END)

        assert len(activities) == 100
        gets = network.calls("GET")
        assert [request["params"]["start"] for request in gets] == [0, 99, 100]
        assert all(request["url"].endswith(_ACTIVITIES_PATH) for request in gets)
        assert gets[0]["params"] == {
            "startDate": "2026-09-29",
            "endDate": "2026-10-01",
            "sortOrder": "asc",
            "excludeChildren": "true",
            "limit": 99,
            "start": 0,
        }
        assert gets[0]["headers"]["Accept"] == "application/json"

    def test_a_short_page_does_not_end_the_list(self, network, client):
        network.exchanges = [_token()]
        network.gets = [_json([{"activityId": 1}]), _json([])]

        client.get_activities_by_date(_START, _END)

        assert len(network.calls("GET")) == 2

    def test_the_offset_moves_by_what_a_capped_page_held(self, network, client):
        network.exchanges = [_token()]
        network.gets = [
            _json([{"activityId": n} for n in range(50)]),
            _json([{"activityId": n} for n in range(50, 100)]),
            _json([]),
        ]

        activities = client.get_activities_by_date(_START, _END)

        assert [activity["activityId"] for activity in activities] == list(range(100))
        assert [request["params"]["start"] for request in network.calls("GET")] == [0, 50, 100]

    def test_a_page_that_repeats_the_previous_one_raises(self, network, client):
        network.exchanges = [_token()]
        network.gets = [_json([{"activityId": 1}, {"activityId": 2}]), _json([{"activityId": 1}, {"activityId": 2}])]

        with pytest.raises(core_exceptions.UpstreamError):
            client.get_activities_by_date(_START, _END)

        assert len(network.calls("GET")) == 2

    def test_an_empty_body_ends_the_list(self, network, client):
        network.exchanges = [_token()]
        network.gets = [httpx2.Response(200)]

        assert client.get_activities_by_date(_START, _END) == []


class TestDownload:
    def test_the_archive_is_asked_for_as_a_zip_and_written(self, network, client, tmp_path):
        network.exchanges = [_token()]
        network.gets = [httpx2.Response(200, content=b"PK\x03\x04")]

        client.download_original(7, tmp_path / "7.zip")

        assert (tmp_path / "7.zip").read_bytes() == b"PK\x03\x04"
        get = network.calls("GET")[0]
        assert get["url"].endswith("/download-service/files/activity/7")
        assert get["headers"]["accept"] == "application/x-zip-compressed"
        assert get["stream"] is True

    def test_an_expired_token_is_exchanged_and_the_archive_asked_for_again(self, network, client, tmp_path):
        network.exchanges = [_token(), _token("second")]
        refused = httpx2.Response(401, content=iter([b"refused"]))
        network.gets = [refused, httpx2.Response(200, content=b"PK")]

        client.download_original(7, tmp_path / "7.zip")

        assert (tmp_path / "7.zip").read_bytes() == b"PK"
        assert refused.is_closed
        assert network.calls("GET")[1]["headers"]["authorization"] == "Bearer second"

    def test_an_archive_past_the_cap_is_refused_before_it_is_read_whole(self, network, client, tmp_path, monkeypatch):
        monkeypatch.setattr(core_file_uploads, "max_bytes_for", lambda _kind: 2 * garmin_constants.DOWNLOAD_CHUNK_BYTES)
        sent: list[int] = []

        def chunks():
            for number in range(100):
                sent.append(number)
                yield b"x" * garmin_constants.DOWNLOAD_CHUNK_BYTES

        network.exchanges = [_token()]
        answer = httpx2.Response(200, content=chunks())
        network.gets = [answer]

        with pytest.raises(core_exceptions.PayloadTooLargeError):
            client.download_original(7, tmp_path / "7.zip")

        assert sent == [0, 1, 2]
        assert answer.is_closed
        assert list(tmp_path.iterdir()) == []

    def test_an_empty_archive_raises(self, network, client, tmp_path):
        network.exchanges = [_token()]
        network.gets = [httpx2.Response(200)]

        with pytest.raises(core_exceptions.UpstreamError):
            client.download_original(7, tmp_path / "7.zip")


class TestHealth:
    def test_body_composition_is_flattened_over_the_days(self, network, client):
        network.exchanges = [_token()]
        network.gets = [
            _json(
                {
                    "dailyWeightSummaries": [
                        {"summaryDate": "2026-09-29", "allWeightMetrics": [{"weight": 70000}, {"weight": 70100}]},
                        {"summaryDate": "2026-09-30", "allWeightMetrics": None},
                        {"summaryDate": "2026-10-01"},
                        {"summaryDate": "2026-10-02", "allWeightMetrics": [{"weight": 69000}]},
                    ]
                }
            )
        ]

        answer = client.get_body_composition(_START, _END)

        assert answer == {"dateWeightList": [{"weight": 70000}, {"weight": 70100}, {"weight": 69000}]}
        get = network.calls("GET")[0]
        assert get["url"].endswith("/weight-service/weight/range/2026-09-29/2026-10-01")
        assert get["params"] == {"includeAll": "true"}

    @pytest.mark.parametrize("body", [{}, {"dailyWeightSummaries": None}, None])
    def test_body_composition_with_no_summaries_is_empty(self, network, client, body):
        network.exchanges = [_token()]
        network.gets = [_json(body) if body is not None else httpx2.Response(200)]

        assert client.get_body_composition(_START, _END) == {"dateWeightList": []}

    def test_daily_steps_are_returned_as_they_came(self, network, client):
        network.exchanges = [_token()]
        steps = [{"calendarDate": "2026-09-29", "totalSteps": 1000}]
        network.gets = [_json(steps)]

        assert client.get_daily_steps(_START, _END) == steps

        assert network.calls("GET")[0]["url"].endswith("/usersummary-service/stats/steps/daily/2026-09-29/2026-10-01")

    def test_each_sleep_summary_is_wrapped_with_the_resting_heart_rate_and_hrv_of_its_day(self, network, client):
        network.exchanges = [_token()]
        network.gets = [
            _json([{"calendarDate": "2026-09-29"}, {"calendarDate": "2026-09-30"}]),
            _json(
                {
                    "data": [
                        {"calendarDate": "2026-09-29", "heartRate": {"restingValue": 48, "minValue": 45}},
                        {"calendarDate": "2026-09-30", "heartRate": {"restingValue": 50, "minValue": 46}},
                    ]
                }
            ),
            _json(
                {
                    "hrvSummaries": [
                        {"calendarDate": "2026-09-29", "status": "BALANCED", "lastNightAvg": 60},
                        {"calendarDate": "2026-09-30", "status": "LOW", "lastNightAvg": 41},
                    ]
                }
            ),
        ]

        answers = client.get_sleep(_START, _END)

        assert answers == [
            {
                "dailySleepDTO": {"calendarDate": "2026-09-29"},
                "restingHeartRate": 48,
                "hrvStatus": "BALANCED",
                "avgOvernightHrv": 60,
            },
            {
                "dailySleepDTO": {"calendarDate": "2026-09-30"},
                "restingHeartRate": 50,
                "hrvStatus": "LOW",
                "avgOvernightHrv": 41,
            },
        ]
        sleep, summaries, hrv = network.calls("GET")
        assert sleep["url"].endswith("/sleep-service/sleep/dailySleepSummariesByDate")
        assert sleep["params"] == {"startDate": "2026-09-29", "endDate": "2026-10-01"}
        assert summaries["url"].endswith("/usersummary-service/v2/dailysummaries")
        assert summaries["params"] == {"startDate": "2026-09-29", "endDate": "2026-10-01"}
        assert hrv["url"].endswith("/hrv-service/hrv/daily/2026-09-29/2026-10-01")

    @pytest.mark.parametrize(
        ("summaries", "hrv"),
        [
            # Garmin Connect answers a window without HRV with 204
            (_json({"data": [{"calendarDate": "2026-09-29", "heartRate": None}]}), httpx2.Response(204)),
            (_json({"data": [{"calendarDate": "2026-09-30", "heartRate": {"restingValue": 50}}]}), _json({})),
            (httpx2.Response(200), _json({"hrvSummaries": [{"calendarDate": "2026-09-30", "status": "LOW"}]})),
        ],
        ids=["no heart rate and no HRV", "another day and no HRV summaries", "no summaries and another night"],
    )
    def test_a_night_whose_day_has_no_resting_heart_rate_or_hrv_has_none(self, network, client, summaries, hrv):
        network.exchanges = [_token()]
        network.gets = [_json([{"calendarDate": "2026-09-29"}]), summaries, hrv]

        assert client.get_sleep(_START, _END) == [
            {
                "dailySleepDTO": {"calendarDate": "2026-09-29"},
                "restingHeartRate": None,
                "hrvStatus": None,
                "avgOvernightHrv": None,
            }
        ]

    def test_no_sleep_is_an_empty_list(self, network, client):
        network.exchanges = [_token()]
        network.gets = [httpx2.Response(200)]

        assert client.get_sleep(_START, _END) == []
        # A window without a night needs no resting heart rate or HRV status
        assert len(network.calls("GET")) == 1


class TestSecrecy:
    @staticmethod
    def _assert_no_secret(text: str) -> None:
        assert _KEY not in text
        assert _TOKEN not in text

    def _chain(self, exc: BaseException) -> list[BaseException]:
        chain: list[BaseException] = []
        current: BaseException | None = exc
        while current is not None:
            chain.append(current)
            current = current.__cause__ or current.__context__
        return chain

    def test_no_secret_is_in_the_logs(self, network, client, caplog):
        caplog.set_level(logging.DEBUG)
        network.exchanges = [_token()]
        network.gets = [_json([])]

        client.get_daily_steps(_START, _END)

        self._assert_no_secret(caplog.text)

    @pytest.mark.parametrize(
        ("exchanges", "gets"),
        [
            ([httpx2.Response(401, text=f"bad {_KEY}")], []),
            ([httpx2.Response(429, text=_KEY)], []),
            ([httpx2.Response(500, text=_KEY)], []),
            ([_token("")], []),
            ([_token()], [httpx2.Response(500, text=f"{_KEY} {_TOKEN}")]),
            ([_token()], [httpx2.Response(429, text=_TOKEN)]),
            ([_token(), _token()], [httpx2.Response(401, text=_TOKEN), httpx2.Response(401, text=_TOKEN)]),
            ([_token()], [httpx2.Response(200, content=b"")]),
        ],
    )
    def test_no_secret_is_in_an_error(self, network, client, caplog, exchanges, gets):
        caplog.set_level(logging.DEBUG)
        network.exchanges = list(exchanges)
        network.gets = list(gets)

        with pytest.raises(Exception) as raised:
            client.download_original(7, os.devnull)

        for exc in self._chain(raised.value):
            self._assert_no_secret(str(exc))
            self._assert_no_secret(repr(exc))
        self._assert_no_secret(caplog.text)
