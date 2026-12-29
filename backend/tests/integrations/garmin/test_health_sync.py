"""The Garmin Connect health sync on the real database: body composition, daily steps and sleep."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import garminconnect
import httpx2
import jasil.runtime as jasil_runtime
import pytest
from sqlalchemy import select

import core.database as core_database
import core.exceptions as core_exceptions
import core.sync_runner as core_sync_runner
import modules.health.health_ingestion.events as health_ingestion_events
import modules.health.health_ingestion.sync_service as health_ingestion_sync_service
import modules.health.health_ingestion.sync_state_store as health_ingestion_sync_state_store
import modules.health.health_sleep.integration_service as sleep_integration
import modules.health.health_sleep.models as sleep_models
import modules.health.health_steps.integration_service as steps_integration
import modules.health.health_steps.models as steps_models
import modules.health.health_weight.integration_service as weight_integration
import modules.health.health_weight.models as weight_models
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.health_service as garmin_health_service
from tests._factories import garmin as garmin_factories
from tests._factories.health import (
    make_client_source,
    make_health_sleep,
    make_health_steps,
    make_health_weight,
    store_synced,
)
from tests.integrations.garmin.conftest import notifications_of, stored_token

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
    """Run the shared health sync's recent pull of the days, over the registered Garmin Connect provider."""
    payload = health_ingestion_events.HealthSyncRequestedPayload(
        user_id=user.id,
        job_id=uuid.uuid4(),
        provider=garmin_constants.PROVIDER_NAME,
        recent=True,
        start_date=start.date(),
        end_date=end.date(),
    )
    states = health_ingestion_sync_state_store.HealthSyncStateStore(jasil_runtime.get_state())
    return health_ingestion_sync_service.run_sync(payload, states)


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

    def test_a_night_garmin_could_not_score_is_stored_without_scores_and_the_next_night_follows(
        self, account, linked, rate_limits, committed_sessions
    ):
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload(
            "2026-09-29",
            id=100,
            sleepScores={"overall": {"qualifierKey": "INVALID"}, "totalDuration": {"qualifierKey": "INVALID"}},
        )
        account.sleep["2026-09-30"] = garmin_factories.sleep_payload("2026-09-30", id=101)

        assert _sync(linked, rate_limits, end=_START + timedelta(days=1)) is Outcome.SYNCED

        nights = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert [night.date for night in nights] == [_DAY, _DAY + timedelta(days=1)]
        assert (nights[0].total_sleep_seconds, nights[0].sleep_score_quality, nights[0].sleep_score_duration) == (
            28800,
            None,
            None,
        )

    @pytest.mark.parametrize(
        "payload",
        [
            {"dailySleepDTO": {"id": None}},
            {"dailySleepDTO": {"calendarDate": "2026-09-29", "sleepScores": None}},
            {},
            None,
        ],
    )
    def test_a_day_without_sleep_is_skipped(self, account, linked, rate_limits, committed_sessions, payload):
        account.sleep["2026-09-29"] = payload

        _sync(linked, rate_limits)

        assert _rows(committed_sessions, sleep_models.HealthSleep, linked) == []

    def test_a_day_with_only_a_resting_heart_rate_does_not_hide_the_night_of_another_source(
        self, account, linked, rate_limits, committed_sessions
    ):
        with committed_sessions() as db:
            source = make_client_source(db, linked.id)
            store_synced(db, linked.id, "sleep", data_source=source, date=_DAY, total_sleep_seconds=27000)
            db.commit()
        payload = garmin_factories.sleep_payload("2026-09-29", sleepTimeSeconds=None)
        account.sleep["2026-09-29"] = {**payload, "restingHeartRate": 48}

        _sync(linked, rate_limits)

        [night] = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert (night.source, night.total_sleep_seconds) == ("client", 27000)

    def test_a_night_without_scores_is_stored(self, account, linked, rate_limits, committed_sessions):
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload("2026-09-29", sleepScores=None)
        account.sleep["2026-09-30"] = garmin_factories.sleep_payload(
            "2026-09-30", sleepScores={"overall": None, "totalDuration": None}
        )

        assert _sync(linked, rate_limits, end=_START + timedelta(days=1)) is Outcome.SYNCED

        assert len(_rows(committed_sessions, sleep_models.HealthSleep, linked)) == 2

    def test_a_reading_endurain_does_not_take_is_left_out_of_its_night(
        self, account, linked, rate_limits, committed_sessions
    ):
        account.sleep["2026-09-29"] = {
            **garmin_factories.sleep_payload("2026-09-29", lowestSpO2Value=65, averageSpO2Value=94.0),
            "restingHeartRate": 0,
        }

        assert _sync(linked, rate_limits) is Outcome.SYNCED

        [night] = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert (night.lowest_spo2_percent, night.resting_heart_rate) == (None, None)
        assert (night.avg_spo2_percent, night.total_sleep_seconds) == (94, 28800)

    def test_a_night_that_ends_before_it_starts_costs_nothing_else(
        self, account, linked, rate_limits, committed_sessions
    ):
        account.sleep["2026-09-29"] = garmin_factories.sleep_payload(
            "2026-09-29", sleepStartTimestampGMT=1759200000000, sleepEndTimestampGMT=1759100000000
        )
        account.sleep["2026-09-30"] = garmin_factories.sleep_payload("2026-09-30")
        account.daily_steps = [garmin_factories.steps_entry("2026-09-29", 9000)]

        assert _sync(linked, rate_limits, end=_START + timedelta(days=1)) is Outcome.SYNCED

        nights = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert [night.date for night in nights] == [_DAY + timedelta(days=1)]
        assert [row.steps for row in _rows(committed_sessions, steps_models.HealthSteps, linked)] == [9000]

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
            datetime.fromtimestamp(1790643292, tz=UTC).replace(tzinfo=None),
            datetime.fromtimestamp(1790672752, tz=UTC).replace(tzinfo=None),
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

        assert _sync(linked, rate_limits, end=_START + timedelta(days=1)) is Outcome.SYNCED

        assert account.called("get_daily_steps") == [(("2026-09-29", "2026-09-30"),)]
        assert [row.steps for row in _rows(committed_sessions, steps_models.HealthSteps, linked)] == [500]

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

        with (
            pytest.raises(core_exceptions.TooManyRequestsError) as raised,
            garmin_health_service.open_account(linked.id, rate_limits) as fetch_window,
        ):
            list(fetch_window(_DAY, _DAY))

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

    def test_a_failing_sleep_call_keeps_the_steps_and_the_weight(
        self, account, linked, rate_limits, committed_sessions
    ):
        account.body_composition = [garmin_factories.body_composition_entry("2026-09-29")]
        account.daily_steps = [garmin_factories.steps_entry("2026-09-29", 9000)]
        account.fail("get_sleep_data", RuntimeError("garmin 500"))

        with pytest.raises(RuntimeError, match="garmin 500"):
            _sync(linked, rate_limits)

        assert len(_rows(committed_sessions, weight_models.HealthWeight, linked)) == 1
        assert [row.steps for row in _rows(committed_sessions, steps_models.HealthSteps, linked)] == [9000]

    def test_the_nights_fetched_before_a_rate_limit_are_kept(self, account, linked, rate_limits, committed_sessions):
        for offset in range(3):
            day = (_START + timedelta(days=offset)).date().isoformat()
            account.sleep[day] = garmin_factories.sleep_payload(day)

        def limit_the_third_night(method: str) -> None:
            if len(account.called("get_sleep_data")) == 3:
                account.fail("get_sleep_data", garminconnect.GarminConnectTooManyRequestsError("429"))

        account.on_call = limit_the_third_night

        _sync(linked, rate_limits, end=_START + timedelta(days=2))

        nights = _rows(committed_sessions, sleep_models.HealthSleep, linked)
        assert [night.date for night in nights] == [_DAY, _DAY + timedelta(days=1)]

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

    def test_a_long_range_is_asked_for_in_windows_of_twenty_eight_days(self, account, linked, rate_limits):
        _sync(linked, rate_limits, end=_START + timedelta(days=59))

        windows = [("2026-09-29", "2026-10-26"), ("2026-10-27", "2026-11-23"), ("2026-11-24", "2026-11-27")]
        assert account.called("get_daily_steps") == [(window,) for window in windows]
        assert account.called("get_body_composition") == [(window,) for window in windows]
        assert len(account.called("get_sleep_data")) == 60
