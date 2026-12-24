"""The Garmin Connect health sync on the real database: body composition, daily steps and sleep."""

import json
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import garminconnect
import httpx2
import pytest
from sqlalchemy import select

import core.database as core_database
import core.exceptions as core_exceptions
import core.sync_runner as core_sync_runner
import modules.garmin.constants as garmin_constants
import modules.garmin.health_service as garmin_health_service
import modules.health.health_sleep.integration_service as sleep_integration
import modules.health.health_sleep.models as sleep_models
import modules.health.health_steps.integration_service as steps_integration
import modules.health.health_steps.models as steps_models
import modules.health.health_weight.integration_service as weight_integration
import modules.health.health_weight.models as weight_models
from tests._factories import garmin as garmin_factories
from tests._factories.health import make_health_sleep, make_health_steps, make_health_weight
from tests.garmin.conftest import notifications_of, stored_token

_DAY = date(2026, 9, 29)
_START = datetime(2026, 9, 29, tzinfo=UTC)

# Two nights as the Personal API's dailySleepSummariesByDate answers them, from a real answer with its values replaced
_PERSONAL_API_SLEEP = json.loads((Path(__file__).parent / "fixtures" / "personal_api_sleep.json").read_text())
# The two nights' days as the Personal API's v2/dailysummaries answers them, shaped by its OpenAPI document
_PERSONAL_API_DAILY_SUMMARIES = {
    "data": [
        {"calendarDate": "2026-09-29", "heartRate": {"minValue": 45, "maxValue": 150, "restingValue": 48}},
        {"calendarDate": "2026-09-30", "heartRate": {"minValue": 46, "maxValue": 140, "restingValue": 50}},
    ]
}
# The two nights' HRV as the Personal API's hrv/daily answers it, shaped by its OpenAPI document
_PERSONAL_API_HRV = {
    "hrvSummaries": [
        {"calendarDate": "2026-09-29", "lastNightAvg": 60, "status": "BALANCED"},
        {"calendarDate": "2026-09-30", "lastNightAvg": 0, "status": "NONE"},
    ]
}
# A weigh-in, and one before the window, as the Personal API's weight/range?includeAll=true answers them
_PERSONAL_API_WEIGHT = json.loads((Path(__file__).parent / "fixtures" / "personal_api_weight.json").read_text())
# A window without a weigh-in, as the Personal API's weight/range?includeAll=true answers it
_PERSONAL_API_NO_WEIGH_IN = {
    "dailyWeightSummaries": [],
    "totalAverage": {
        "from": 1790640000000,
        "until": 1790812799999,
        "weight": None,
        "bmi": None,
        "bodyFat": None,
        "bodyWater": None,
        "boneMass": None,
        "muscleMass": None,
        "physiqueRating": None,
        "visceralFat": None,
        "metabolicAge": None,
    },
    "previousDateWeight": None,
    "nextDateWeight": None,
}

Outcome = core_sync_runner.SyncOutcome
Kind = garmin_constants.SyncKind


def _sync(user, rate_limits, start: datetime = _START, end: datetime = _START):
    return garmin_health_service.sync_health_window(start.date(), end.date(), user.id, rate_limits)


def _rows(sessions, model, user):
    with sessions() as db:
        return list(db.scalars(select(model).where(model.user_id == user.id).order_by(model.date)))


class TestSleep:
    def test_a_night_is_stored_as_garmin_with_its_id_and_times(self, account, linked, rate_limits, committed_sessions):
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload(
            "2026-09-29", avgHeartRate=52.4, deepSleepSeconds=5400
        )

        assert _sync(linked, rate_limits) is Outcome.SYNCED

        [night] = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert (night.date, night.source, night.garminconnect_sleep_id, night.total_sleep_seconds) == (
            _DAY,
            "garmin",
            "1759000000000",
            28800,
        )
        assert (night.avg_heart_rate, night.deep_sleep_seconds) == (52, 5400)
        assert night.sleep_start_time_gmt == datetime.fromtimestamp(1759100000, tz=UTC)

    def test_stages_scores_and_hrv_are_stored_and_unknown_ones_dropped(
        self, account, linked, rate_limits, committed_sessions
    ):
        payload = garmin_factories.sleep_payload(
            "2026-09-29",
            sleepScores={
                "overall": {"value": 81, "qualifierKey": "GOOD"},
                "totalDuration": {"qualifierKey": "EXCELLENT"},
                "stress": {"qualifierKey": "FAIR"},
                "awakeCount": {"qualifierKey": "NOT_A_SCORE"},
            },
        )
        payload["hrvStatus"] = "BALANCED"
        payload["restingHeartRate"] = 48
        payload["sleepLevels"] = [
            {"activityLevel": 0, "startGMT": "2026-09-29T00:00:00.0", "endGMT": "2026-09-29T00:30:00.0"},
            {"activityLevel": 2, "startGMT": "2026-09-29T00:30:00.0", "endGMT": "2026-09-29T01:00:00.0"},
            {"activityLevel": 9, "startGMT": "2026-09-29T01:00:00.0", "endGMT": "2026-09-29T01:30:00.0"},
            {"activityLevel": None, "startGMT": None, "endGMT": None},
            {"activityLevel": 3, "startGMT": None, "endGMT": None},
        ]
        account.sleep["2026-09-29"] = payload

        _sync(linked, rate_limits)

        [night] = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert (night.sleep_score_overall, night.sleep_score_quality, night.sleep_score_duration) == (
            81,
            "GOOD",
            "EXCELLENT",
        )
        assert (night.hrv_status, night.resting_heart_rate, night.sleep_stress_score) == ("BALANCED", 48, "FAIR")
        assert night.awake_count_score is None
        assert [(stage["stage_type"], stage["duration_seconds"]) for stage in night.sleep_stages] == [
            (0, 1800),
            (2, 1800),
            (3, None),
        ]

    @pytest.mark.parametrize("payload", [{"dailySleepDTO": {"id": None}}, {}, None])
    def test_a_day_without_sleep_is_skipped(self, account, linked, rate_limits, committed_sessions, payload):
        account.sleep["2026-09-29"] = payload

        _sync(linked, rate_limits)

        assert _rows(committed_sessions, sleep_models.HealthSleep, linked) == []

    def test_a_dto_without_sleep_time_is_skipped(self, account, linked, rate_limits, committed_sessions):
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload("2026-09-29", sleepTimeSeconds=None)

        _sync(linked, rate_limits)

        assert _rows(committed_sessions, sleep_models.HealthSleep, linked) == []

    def test_every_day_of_the_window_is_asked_for_once(self, account, linked, rate_limits, committed_sessions):
        for offset in range(3):
            day = (_DAY + timedelta(days=offset)).isoformat()
            account.sleep[day] = garmin_factories.sleep_payload(day, id=100 + offset)

        _sync(linked, rate_limits, end=_START + timedelta(days=2))

        assert account.called("get_sleep_data") == [("2026-09-29",), ("2026-09-30",), ("2026-10-01",)]
        assert len(_rows(committed_sessions, sleep_models.HealthSleep, linked)) == 3

    def test_a_night_with_a_manual_record_keeps_it_as_the_dates_value_and_gains_a_garmin_one(
        self, account, linked, rate_limits, committed_sessions
    ):
        with committed_sessions() as db:
            make_health_sleep(db, linked.id, date=_DAY, total_sleep_seconds=1000)
            db.commit()
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload("2026-09-29")

        _sync(linked, rate_limits)

        nights = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert {(night.source, night.total_sleep_seconds) for night in nights} == {("manual", 1000), ("garmin", 28800)}
        with committed_sessions() as db:
            assert sleep_integration.get_resolved_health_sleep(linked.id, _DAY, db).total_sleep_seconds == 1000

    def test_a_night_garmin_wrote_is_updated(self, account, linked, rate_limits, committed_sessions):
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload("2026-09-29", sleepTimeSeconds=20000)
        _sync(linked, rate_limits)
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload("2026-09-29", sleepTimeSeconds=21000)

        _sync(linked, rate_limits)

        [night] = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert night.total_sleep_seconds == 21000

    def test_the_breaths_per_minute_keep_their_decimal(self, account, linked, rate_limits, committed_sessions):
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload(
            "2026-09-29", averageRespirationValue=14.6, lowestRespirationValue=11.0, highestRespirationValue=18.2
        )

        _sync(linked, rate_limits)

        [night] = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert (night.avg_respiration, night.lowest_respiration, night.highest_respiration) == (
            Decimal("14.6"),
            Decimal("11.0"),
            Decimal("18.2"),
        )

    def test_the_overnight_hrv_and_restless_moments_are_stored(self, account, linked, rate_limits, committed_sessions):
        account.sleep["2026-09-29"] = {
            **garmin_factories.sleep_payload("2026-09-29"),
            "avgOvernightHrv": 57.5,
            "restlessMomentsCount": 31,
        }

        _sync(linked, rate_limits)

        [night] = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert (night.overnight_hrv_ms, night.restless_moments_count) == (Decimal("57.5"), 31)

    @pytest.mark.parametrize("hrv", [0, 301, None])
    def test_an_overnight_hrv_that_is_no_reading_is_left_out(
        self, account, linked, rate_limits, committed_sessions, hrv
    ):
        account.sleep["2026-09-29"] = {**garmin_factories.sleep_payload("2026-09-29"), "avgOvernightHrv": hrv}

        assert _sync(linked, rate_limits) is Outcome.SYNCED

        [night] = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert night.overnight_hrv_ms is None

    def test_an_old_night_takes_its_hrv_from_the_hrv_history(self, account, linked, rate_limits, committed_sessions):
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload("2026-09-29")
        account.hrv = [{"calendarDate": "2026-09-29", "lastNightAvg": 60, "status": "BALANCED"}]

        _sync(linked, rate_limits)

        [night] = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert (night.overnight_hrv_ms, night.hrv_status) == (60, "BALANCED")

    def test_a_reading_garmin_leaves_out_is_kept(self, account, linked, rate_limits, committed_sessions):
        with committed_sessions() as db:
            make_health_sleep(
                db,
                linked.id,
                date=_DAY,
                source="garmin",
                overnight_hrv_ms=61.0,
                restless_moments_count=12,
                awake_count=3,
            )
            db.commit()
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload("2026-09-29", awakeCount=None)

        _sync(linked, rate_limits)

        [night] = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert (night.overnight_hrv_ms, night.restless_moments_count) == (61, 12)
        assert (night.awake_count, night.total_sleep_seconds) == (3, 28800)


class TestBodyComposition:
    def test_a_weigh_in_is_stored_in_kilograms_as_garmin(self, account, linked, rate_limits, committed_sessions):
        account.body_composition = [garmin_factories.body_composition_entry("2026-09-29")]

        _sync(linked, rate_limits)

        [weight] = _rows(committed_sessions, weight_models.HealthWeight, linked)
        assert (weight.date, weight.source, weight.weight_kg) == (_DAY, "garmin", Decimal("75.00"))
        assert (weight.bone_mass_kg, weight.muscle_mass_kg, weight.metabolic_age) == (
            Decimal("3.20"),
            Decimal("35.00"),
            30,
        )

    @pytest.mark.parametrize("metabolic_age", [0, 151])
    def test_a_metabolic_age_outside_one_to_a_hundred_fifty_is_a_bad_reading(
        self, account, linked, rate_limits, committed_sessions, metabolic_age
    ):
        account.body_composition = [garmin_factories.body_composition_entry("2026-09-29", metabolicAge=metabolic_age)]

        _sync(linked, rate_limits)

        [weight] = _rows(committed_sessions, weight_models.HealthWeight, linked)
        assert weight.metabolic_age is None

    def test_a_weigh_in_without_a_weight_is_skipped(self, account, linked, rate_limits, committed_sessions):
        account.body_composition = [garmin_factories.body_composition_entry("2026-09-29", weight_g=None)]

        _sync(linked, rate_limits)

        assert _rows(committed_sessions, weight_models.HealthWeight, linked) == []

    def test_a_weigh_in_without_bone_or_muscle_mass_stores_none(self, account, linked, rate_limits, committed_sessions):
        account.body_composition = [
            garmin_factories.body_composition_entry("2026-09-29", boneMass=None, muscleMass=None)
        ]

        _sync(linked, rate_limits)

        [weight] = _rows(committed_sessions, weight_models.HealthWeight, linked)
        assert (weight.bone_mass_kg, weight.muscle_mass_kg) == (None, None)

    @pytest.mark.parametrize("newest_first", [True, False])
    def test_a_day_with_several_weigh_ins_stores_the_whole_of_its_last(
        self, account, linked, rate_limits, committed_sessions, newest_first
    ):
        morning = garmin_factories.body_composition_entry("2026-09-29", 75000.0, timestampGMT=1790663400000)
        evening = garmin_factories.body_composition_entry(
            "2026-09-29", 74000.0, bodyFat=None, timestampGMT=1790703000000
        )
        account.body_composition = [evening, morning] if newest_first else [morning, evening]

        _sync(linked, rate_limits)

        [weight] = _rows(committed_sessions, weight_models.HealthWeight, linked)
        assert (weight.weight_kg, weight.body_fat_percent) == (Decimal("74.00"), None)

    def test_a_window_with_no_weigh_in_stores_nothing(self, account, linked, rate_limits, committed_sessions):
        assert _sync(linked, rate_limits) is Outcome.SYNCED

        assert _rows(committed_sessions, weight_models.HealthWeight, linked) == []

    def test_a_day_with_a_manual_record_keeps_it_as_the_days_value_and_gains_a_garmin_one(
        self, account, linked, rate_limits, committed_sessions
    ):
        with committed_sessions() as db:
            make_health_weight(db, linked.id, date=_DAY, weight_kg=80)
            db.commit()
        account.body_composition = [garmin_factories.body_composition_entry("2026-09-29")]

        _sync(linked, rate_limits)

        weights = _rows(committed_sessions, weight_models.HealthWeight, linked)
        assert {(weight.source, weight.weight_kg) for weight in weights} == {
            ("manual", Decimal("80.00")),
            ("garmin", Decimal("75.00")),
        }
        with committed_sessions() as db:
            assert weight_integration.get_latest_health_weight(linked.id, _DAY, db).weight_kg == 80

    def test_a_garmin_record_is_updated(self, account, linked, rate_limits, committed_sessions):
        account.body_composition = [garmin_factories.body_composition_entry("2026-09-29", weight_g=70000.0)]
        _sync(linked, rate_limits)
        account.body_composition = [garmin_factories.body_composition_entry("2026-09-29", weight_g=71000.0)]

        _sync(linked, rate_limits)

        [weight] = _rows(committed_sessions, weight_models.HealthWeight, linked)
        assert weight.weight_kg == Decimal("71.00")


class TestDailySteps:
    def test_a_day_is_stored_as_garmin(self, account, linked, rate_limits, committed_sessions):
        account.daily_steps = [garmin_factories.steps_entry("2026-09-29", 9000)]

        _sync(linked, rate_limits)

        [steps] = _rows(committed_sessions, steps_models.HealthSteps, linked)
        assert (steps.date, steps.steps, steps.source) == (_DAY, 9000, "garmin")

    def test_a_zero_step_first_day_does_not_hide_the_rest_of_the_range(
        self, account, linked, rate_limits, committed_sessions
    ):
        account.daily_steps = [
            garmin_factories.steps_entry("2026-09-29", 0),
            garmin_factories.steps_entry("2026-09-30", 4000),
        ]

        _sync(linked, rate_limits, end=_START + timedelta(days=1))

        assert [
            (row.date.isoformat(), row.steps) for row in _rows(committed_sessions, steps_models.HealthSteps, linked)
        ] == [
            ("2026-09-29", 0),
            ("2026-09-30", 4000),
        ]

    def test_a_day_without_a_step_count_is_skipped(self, account, linked, rate_limits, committed_sessions):
        account.daily_steps = [garmin_factories.steps_entry("2026-09-29", None)]

        _sync(linked, rate_limits)

        assert _rows(committed_sessions, steps_models.HealthSteps, linked) == []

    def test_a_day_with_a_manual_record_keeps_it_as_the_days_value_and_gains_a_garmin_one(
        self, account, linked, rate_limits, committed_sessions
    ):
        with committed_sessions() as db:
            make_health_steps(db, linked.id, date=_DAY, steps=100)
            db.commit()
        account.daily_steps = [garmin_factories.steps_entry("2026-09-29", 9000)]

        _sync(linked, rate_limits)

        stored = _rows(committed_sessions, steps_models.HealthSteps, linked)
        assert {(steps.source, steps.steps) for steps in stored} == {("manual", 100), ("garmin", 9000)}
        with committed_sessions() as db:
            assert steps_integration.get_resolved_health_steps(linked.id, _DAY, db).steps == 100

    def test_a_garmin_record_is_updated(self, account, linked, rate_limits, committed_sessions):
        account.daily_steps = [garmin_factories.steps_entry("2026-09-29", 100)]
        _sync(linked, rate_limits)
        account.daily_steps = [garmin_factories.steps_entry("2026-09-29", 200)]

        _sync(linked, rate_limits)

        [steps] = _rows(committed_sessions, steps_models.HealthSteps, linked)
        assert steps.steps == 200


class TestKeyLinked:
    """A key-linked account's health, from answers shaped as the Personal API's real ones."""

    @staticmethod
    def _answer(personal_api, sleep, weight=_PERSONAL_API_NO_WEIGH_IN):
        personal_api.exchanges = [httpx2.Response(200, text="token")]
        personal_api.gets = [
            httpx2.Response(200, json=weight),
            httpx2.Response(200, json=[]),
            httpx2.Response(200, json=sleep),
        ]
        if sleep:
            personal_api.gets += [
                httpx2.Response(200, json=_PERSONAL_API_DAILY_SUMMARIES),
                httpx2.Response(200, json=_PERSONAL_API_HRV),
            ]

    def test_the_nights_are_stored_with_their_millisecond_times(
        self, personal_api, key_linked, rate_limits, committed_sessions
    ):
        self._answer(personal_api, _PERSONAL_API_SLEEP)

        assert _sync(key_linked, rate_limits, end=_START + timedelta(days=1)) is Outcome.SYNCED

        first, second = _rows(committed_sessions, sleep_models.HealthSleep, key_linked)
        assert (first.date, first.source, first.garminconnect_sleep_id) == (_DAY, "garmin", "1790639692000")
        assert (first.sleep_start_time_gmt, first.sleep_end_time_gmt) == (
            datetime.fromtimestamp(1790639692, tz=UTC),
            datetime.fromtimestamp(1790669152, tz=UTC),
        )
        assert (first.sleep_start_time_local, first.sleep_end_time_local) == (
            datetime.fromtimestamp(1790643292, tz=UTC),
            datetime.fromtimestamp(1790672752, tz=UTC),
        )
        assert (first.total_sleep_seconds, first.deep_sleep_seconds, first.avg_heart_rate) == (27000, 5400, 55)
        assert (first.avg_spo2_percent, first.lowest_spo2_percent, first.avg_respiration) == (95, 90, 15)
        assert (first.sleep_score_overall, first.sleep_score_quality, first.sleep_score_duration) == (
            80,
            "FAIR",
            "EXCELLENT",
        )
        # The resting heart rate and HRV status come from the day's summary and HRV summary
        assert (first.resting_heart_rate, first.hrv_status) == (48, "BALANCED")
        # The Personal API sends no stages or skin temperature with a night
        assert (first.sleep_stages, first.avg_skin_temp_deviation) == (None, None)
        assert (second.date, second.total_sleep_seconds) == (_DAY + timedelta(days=1), 25200)
        # An HRV status Endurain does not know is dropped, and so is the HRV of a night without one
        assert (second.resting_heart_rate, second.hrv_status) == (50, None)
        assert (first.overnight_hrv_ms, second.overnight_hrv_ms) == (60, None)
        assert _rows(committed_sessions, weight_models.HealthWeight, key_linked) == []

    def test_a_night_synced_with_a_password_keeps_what_a_key_does_not_reach(
        self, personal_api, key_linked, rate_limits, committed_sessions
    ):
        stages = [{"stage_type": "deep", "duration_seconds": 1800}]
        with committed_sessions() as db:
            make_health_sleep(
                db,
                key_linked.id,
                date=_DAY,
                source="garmin",
                avg_skin_temp_deviation=0.3,
                restless_moments_count=12,
                sleep_stages=stages,
            )
            db.commit()
        self._answer(personal_api, _PERSONAL_API_SLEEP)

        _sync(key_linked, rate_limits, end=_START + timedelta(days=1))

        first, _second = _rows(committed_sessions, sleep_models.HealthSleep, key_linked)
        assert (first.avg_skin_temp_deviation, first.restless_moments_count) == (Decimal("0.3"), 12)
        assert [stage["duration_seconds"] for stage in first.sleep_stages] == [1800]
        assert first.total_sleep_seconds == 27000

    def test_a_night_the_answer_leaves_out_does_not_stop_the_others(
        self, personal_api, key_linked, rate_limits, committed_sessions
    ):
        self._answer(personal_api, _PERSONAL_API_SLEEP)

        assert _sync(key_linked, rate_limits, end=_START + timedelta(days=2)) is Outcome.SYNCED

        nights = _rows(committed_sessions, sleep_models.HealthSleep, key_linked)
        assert [night.date for night in nights] == [_DAY, _DAY + timedelta(days=1)]

    def test_a_weigh_in_is_stored_in_kilograms_and_the_one_before_the_window_is_not(
        self, personal_api, key_linked, rate_limits, committed_sessions
    ):
        self._answer(personal_api, [], weight=_PERSONAL_API_WEIGHT)

        assert _sync(key_linked, rate_limits) is Outcome.SYNCED

        [weight] = _rows(committed_sessions, weight_models.HealthWeight, key_linked)
        assert (weight.date, weight.source, weight.weight_kg, weight.bmi) == (
            _DAY,
            "garmin",
            Decimal("70.00"),
            Decimal("22.50"),
        )
        assert (weight.body_fat_percent, weight.body_water_percent) == (Decimal("18.50"), Decimal("55.00"))
        assert (weight.bone_mass_kg, weight.muscle_mass_kg, weight.metabolic_age) == (
            Decimal("3.00"),
            Decimal("32.00"),
            None,
        )

    def test_a_deleted_key_unlinks_the_account_and_tells_the_user(
        self, personal_api, key_linked, rate_limits, committed_sessions
    ):
        # Garmin Connect answers the exchange of a deleted key with 404
        personal_api.exchanges = [httpx2.Response(404)]

        assert _sync(key_linked, rate_limits) is Outcome.NOTHING

        assert personal_api.calls("GET") == []
        assert stored_token(committed_sessions, key_linked.id) is None
        assert len(notifications_of(committed_sessions, key_linked.id)) == 1

    def test_a_call_refused_with_a_fresh_token_fails_the_sync_and_keeps_the_link(
        self, personal_api, key_linked, rate_limits, committed_sessions
    ):
        personal_api.exchanges = [httpx2.Response(200, text="token"), httpx2.Response(200, text="token")]
        personal_api.gets = [httpx2.Response(403), httpx2.Response(403)]

        with pytest.raises(core_exceptions.UpstreamError):
            _sync(key_linked, rate_limits)

        assert stored_token(committed_sessions, key_linked.id) is not None
        assert notifications_of(committed_sessions, key_linked.id) == []


class TestTheSync:
    def test_a_sync_of_whole_days_reports_that_it_ran(self, account, linked, rate_limits, committed_sessions):
        account.daily_steps = [garmin_factories.steps_entry("2026-09-30", 500)]

        assert (
            garmin_health_service.sync_health_window(_DAY, _DAY + timedelta(days=1), linked.id, rate_limits)
            is Outcome.SYNCED
        )

        assert account.called("get_daily_steps") == [(("2026-09-29", "2026-09-30"),)]
        assert [row.steps for row in _rows(committed_sessions, steps_models.HealthSteps, linked)] == [500]

    def test_an_unlinked_user_is_skipped(self, account, unlinked, rate_limits):
        assert garmin_health_service.sync_health_window(_DAY, _DAY, unlinked.id, rate_limits) is Outcome.NOTHING

        assert account.calls == []

    def test_an_expired_token_unlinks_the_account_and_tells_the_user(
        self, account, linked, rate_limits, committed_sessions
    ):
        account.fail("get_body_composition", garminconnect.GarminConnectAuthenticationError("401"))

        assert _sync(linked, rate_limits) is Outcome.NOTHING

        assert stored_token(committed_sessions, linked.id) is None
        assert len(notifications_of(committed_sessions, linked.id)) == 1

    @pytest.mark.parametrize("method", ["get_body_composition", "get_daily_steps", "get_sleep_data"])
    def test_a_rate_limit_is_recorded_and_surfaces_with_when_it_clears(
        self, account, linked, rate_limits, committed_sessions, method
    ):
        account.fail(method, garminconnect.GarminConnectTooManyRequestsError("429"))
        before = datetime.now(UTC)

        with pytest.raises(core_exceptions.TooManyRequestsError) as raised:
            _sync(linked, rate_limits)

        assert raised.value.scope == core_exceptions.TooManyRequestsScope.PROVIDER
        assert raised.value.retry_at is not None and raised.value.retry_at > before
        assert rate_limits.rate_limited_until(linked.id) == raised.value.retry_at
        assert stored_token(committed_sessions, linked.id) is not None

    @pytest.mark.parametrize("method", ["get_body_composition", "get_daily_steps", "get_sleep_data"])
    def test_a_garmin_error_reaches_the_caller_instead_of_reading_as_no_data(
        self, account, linked, rate_limits, committed_sessions, method
    ):
        account.fail(method, RuntimeError("garmin 500"))

        with pytest.raises(RuntimeError, match="garmin 500"):
            _sync(linked, rate_limits)

        assert stored_token(committed_sessions, linked.id) is not None

    def test_garmin_is_called_with_no_database_connection_checked_out(self, account, linked, rate_limits):
        account.daily_steps = [garmin_factories.steps_entry("2026-09-29", 100)]
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload("2026-09-29")
        checked_out: list[tuple[str, int]] = []
        account.on_call = lambda method: checked_out.append((method, core_database.engine.pool.checkedout()))

        _sync(linked, rate_limits)

        assert {method for method, _ in checked_out} == {
            "get_body_composition",
            "get_daily_steps",
            "get_sleep_data",
            "get_hrv_data_range",
        }
        assert {count for _, count in checked_out} == {0}


def _windows(account, method: str = "get_daily_steps") -> list[tuple[str, str]]:
    return [window for (window,) in account.called(method)]


def _day(offset: int) -> str:
    return (_DAY + timedelta(days=offset)).isoformat()


class TestTheRangeSync:
    """A user's health range sync, in windows of ``HEALTH_WINDOW`` with a cursor in its sync state."""

    @staticmethod
    def _begin(sync_states, user, days: int):
        return sync_states.begin(
            user.id, Kind.HEALTH, conflict="busy", start_date=_DAY, end_date=_DAY + timedelta(days=days - 1)
        )

    @staticmethod
    def _pass(user, job_id, days: int, sync_states, rate_limits, *, deadline):
        """One pass of the sync of ``days`` days from ``_DAY`` that ``_begin`` queues."""
        return garmin_health_service.sync_health_for_dates(
            user.id,
            job_id,
            sync_states,
            rate_limits,
            start_date=_DAY,
            end_date=_DAY + timedelta(days=days - 1),
            deadline=deadline,
        )

    def test_a_sixty_day_range_is_fetched_in_three_chunks_with_the_cursor_moved_between_them(
        self, account, linked, sync_states, rate_limits
    ):
        job = self._begin(sync_states, linked, 60)
        cursors: list[object] = []

        def record_the_cursor(method: str) -> None:
            if method == "get_body_composition":
                cursors.append(sync_states.get(linked.id, Kind.HEALTH).cursor)

        account.on_call = record_the_cursor

        outcome = self._pass(linked, job.id, 60, sync_states, rate_limits, deadline=None)

        assert outcome is Outcome.SYNCED
        assert _windows(account) == [(_day(0), _day(27)), (_day(28), _day(55)), (_day(56), _day(59))]
        assert _windows(account, "get_body_composition") == _windows(account)
        assert account.called("get_sleep_data")[0] == (_day(0),) and len(account.called("get_sleep_data")) == 60
        assert cursors == [None, _DAY + timedelta(days=28), _DAY + timedelta(days=56)]
        assert sync_states.get(linked.id, Kind.HEALTH).cursor == _DAY + timedelta(days=56)
        assert len(account.clients) == 1

    def test_a_pass_past_its_deadline_stops_after_a_chunk_and_the_next_pass_resumes_at_the_cursor(
        self, account, linked, sync_states, rate_limits
    ):
        job = self._begin(sync_states, linked, 60)

        first = self._pass(linked, job.id, 60, sync_states, rate_limits, deadline=time.monotonic() - 1)

        assert first is Outcome.MORE_LEFT
        assert _windows(account) == [(_day(0), _day(27))]
        assert sync_states.get(linked.id, Kind.HEALTH).cursor == _DAY + timedelta(days=28)

        second = self._pass(linked, job.id, 60, sync_states, rate_limits, deadline=None)

        assert second is Outcome.SYNCED
        assert _windows(account)[1:] == [(_day(28), _day(55)), (_day(56), _day(59))]

    def test_the_last_chunk_ends_the_pass_even_past_its_deadline(self, account, linked, sync_states, rate_limits):
        job = self._begin(sync_states, linked, 28)

        outcome = self._pass(linked, job.id, 28, sync_states, rate_limits, deadline=time.monotonic() - 1)

        assert outcome is Outcome.SYNCED
        assert _windows(account) == [(_day(0), _day(27))]

    def test_a_range_one_day_past_a_chunk_ends_with_a_chunk_of_that_one_day(
        self, account, linked, sync_states, rate_limits
    ):
        job = self._begin(sync_states, linked, 29)

        outcome = self._pass(linked, job.id, 29, sync_states, rate_limits, deadline=None)

        assert outcome is Outcome.SYNCED
        assert _windows(account) == [(_day(0), _day(27)), (_day(28), _day(28))]
        assert _windows(account, "get_body_composition") == _windows(account)

    def test_a_one_day_range_is_one_chunk_of_that_day(self, account, linked, sync_states, rate_limits):
        job = self._begin(sync_states, linked, 1)

        outcome = self._pass(linked, job.id, 1, sync_states, rate_limits, deadline=None)

        assert outcome is Outcome.SYNCED
        assert _windows(account) == [(_day(0), _day(0))]
        assert account.called("get_sleep_data") == [(_day(0),)]

    def test_a_rate_limit_mid_range_keeps_the_cursor_of_the_last_finished_chunk(
        self, account, linked, sync_states, rate_limits
    ):
        job = self._begin(sync_states, linked, 60)
        account.fail(
            "get_daily_steps", garminconnect.GarminConnectTooManyRequestsError("429"), key=(_day(28), _day(55))
        )

        with pytest.raises(core_exceptions.TooManyRequestsError):
            self._pass(linked, job.id, 60, sync_states, rate_limits, deadline=None)

        assert sync_states.get(linked.id, Kind.HEALTH).cursor == _DAY + timedelta(days=28)

    def test_a_sync_whose_state_expired_fetches_its_range_again_from_its_first_day(
        self, account, linked, sync_states, rate_limits, committed_sessions
    ):
        account.daily_steps = [garmin_factories.steps_entry(_day(0), 100)]
        job_id = uuid.uuid4()

        first = self._pass(linked, job_id, 60, sync_states, rate_limits, deadline=time.monotonic() - 1)
        sync_states.discard(linked.id, Kind.HEALTH)
        second = self._pass(linked, job_id, 60, sync_states, rate_limits, deadline=None)

        assert (first, second) == (Outcome.MORE_LEFT, Outcome.SYNCED)
        assert _windows(account) == [
            (_day(0), _day(27)),
            (_day(0), _day(27)),
            (_day(28), _day(55)),
            (_day(56), _day(59)),
        ]
        assert [row.steps for row in _rows(committed_sessions, steps_models.HealthSteps, linked)] == [100]
        state = sync_states.get(linked.id, Kind.HEALTH, job_id=job_id)
        assert (state.status, state.cursor) == (garmin_constants.SyncStatus.RUNNING, _DAY + timedelta(days=56))

    def test_a_sync_whose_state_expired_after_a_newer_one_took_its_place_fetches_nothing(
        self, account, linked, sync_states, rate_limits
    ):
        newer = self._begin(sync_states, linked, 60)
        sync_states.set_status(linked.id, Kind.HEALTH, garmin_constants.SyncStatus.SUCCEEDED, job_id=newer.id)

        outcome = self._pass(linked, uuid.uuid4(), 60, sync_states, rate_limits, deadline=None)

        assert outcome is Outcome.NOTHING
        assert account.calls == []
        assert sync_states.read_job(newer)[1].status == garmin_constants.SyncStatus.SUCCEEDED
