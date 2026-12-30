"""The health history of a Garmin data export: what each file gives a day, and what a damaged one costs."""

import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select

import core.exceptions as core_exceptions
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.health.health_sleep.models as sleep_models
import modules.health.health_steps.models as steps_models
import modules.health.health_weight.models as weight_models
import modules.integrations.garmin.export_health_service as export_health
from tests._factories.garmin import export_health_status, export_night, export_summary_day, export_weigh_in
from tests._factories.health import make_health_sleep, make_health_steps
from tests._factories.users import make_user

_DAY = date(2026, 3, 10)
_DAYS = "DI_CONNECT/DI-Connect-Aggregator/UDSFile_2026-01-01_2026-04-10.json"
_NIGHTS = "DI_CONNECT/DI-Connect-Wellness/2026-01-01_2026-04-10_1_sleepData.json"
_BODY = "DI_CONNECT/DI-Connect-Wellness/1_userBioMetrics.json"
_STATUS = "DI_CONNECT/DI-Connect-Wellness/2026-01-01_2026-04-10_1_healthStatusData.json"
_Kind = ingestion_constants.ImportItemKind


@pytest.fixture
def user(db):
    return make_user(db, height=None)


def _import(db, user, files: dict[str, Any]):
    """Import an export that holds the files; each is its list of entries, or its bytes."""
    members = {name: data if isinstance(data, bytes) else json.dumps(data).encode() for name, data in files.items()}
    return {
        health.kind: health
        for health in export_health.import_export_health(
            user.id, lambda name, _max: members.get(name), list(members), db
        )
    }


def _one(db, model):
    db.expire_all()
    return db.scalars(select(model)).one()


class TestSteps:
    def test_a_day_is_stored_as_garmins(self, db, user):
        result = _import(db, user, {_DAYS: [export_summary_day(_DAY, totalSteps=9000)]})

        row = _one(db, steps_models.HealthSteps)
        assert (row.date, row.steps, row.source) == (_DAY, 9000, "garmin")
        assert (list(result[_Kind.STEPS].created), result[_Kind.STEPS].skipped) == ([row.id], 0)

    def test_a_day_the_watch_was_not_worn_is_no_skipped_day(self, db, user):
        result = _import(db, user, {_DAYS: [export_summary_day(_DAY, totalSteps=None)]})

        assert (list(result[_Kind.STEPS].created), result[_Kind.STEPS].skipped) == ([], 0)

    @pytest.mark.parametrize(
        "entry",
        [
            export_summary_day(_DAY, totalSteps=-1),
            export_summary_day(_DAY, totalSteps="9000"),
            export_summary_day(_DAY, totalSteps=2**40),
            export_summary_day(_DAY, totalSteps=9000, calendarDate="not a day"),
            export_summary_day(_DAY, totalSteps=9000, calendarDate="2999-01-01"),
            export_summary_day(_DAY, totalSteps=9000, calendarDate=None),
            "not an entry",
        ],
    )
    def test_a_day_that_cannot_be_stored_is_skipped_without_the_rest(self, db, user, entry):
        good = export_summary_day(date(2026, 3, 11), totalSteps=100)

        result = _import(db, user, {_DAYS: [entry, good]})

        assert _one(db, steps_models.HealthSteps).steps == 100
        assert result[_Kind.STEPS].skipped == 1

    def test_a_day_the_user_entered_keeps_its_own_record(self, db, user):
        make_health_steps(db, user.id, date=_DAY, steps=5)

        _import(db, user, {_DAYS: [export_summary_day(_DAY, totalSteps=9000)]})

        rows = db.scalars(select(steps_models.HealthSteps)).all()
        assert {(row.source, row.steps) for row in rows} == {("manual", 5), ("garmin", 9000)}


class TestSleep:
    def test_a_night_takes_its_times_stages_and_readings(self, db, user):
        night = export_night(
            _DAY,
            napList=[{"napTimeSec": 600}, {"napTimeSec": 300}],
            spo2SleepSummary={"averageSPO2": 95.7, "lowestSPO2": 88},
        )

        result = _import(db, user, {_NIGHTS: [night]})

        row = _one(db, sleep_models.HealthSleep)
        assert (row.date, row.source, list(result[_Kind.SLEEP].created)) == (_DAY, "garmin", [row.id])
        assert (row.sleep_start_time_gmt, row.sleep_end_time_gmt) == (
            datetime(2026, 3, 9, 22, tzinfo=UTC),
            datetime(2026, 3, 10, 6, tzinfo=UTC),
        )
        assert (row.deep_sleep_seconds, row.light_sleep_seconds, row.rem_sleep_seconds, row.awake_sleep_seconds) == (
            5400,
            14400,
            7200,
            1800,
        )
        # The export has no total: it is the time asleep.
        assert row.total_sleep_seconds == 27000
        assert (row.nap_time_seconds, row.unmeasurable_sleep_seconds) == (900, 0)
        assert (row.avg_respiration, row.lowest_respiration, row.highest_respiration) == (
            Decimal("14.6"),
            Decimal("11.0"),
            Decimal("18.2"),
        )
        assert (row.avg_spo2_percent, row.lowest_spo2_percent) == (Decimal("95.7"), 88)
        assert (row.awake_count, row.restless_moments_count, row.avg_sleep_stress, row.avg_stress_level) == (
            2,
            30,
            17,
            17,
        )
        assert row.sleep_score_overall == 81
        # What the export has only as a number, or not at all, stays empty.
        assert (row.sleep_score_quality, row.sleep_stages, row.hrv_status) == (None, None, None)

    def test_a_reading_with_decimals_is_rounded_as_the_sync_rounds_it(self, db, user):
        _import(db, user, {_NIGHTS: [export_night(_DAY, avgSleepStress=17.6, awakeCount=2.4)]})

        row = _one(db, sleep_models.HealthSleep)
        assert (row.avg_sleep_stress, row.awake_count) == (18, 2)

    def test_a_night_takes_its_resting_heart_rate_and_local_times_from_its_day(self, db, user):
        day = export_summary_day(_DAY, restingHeartRate=48, offset_hours=1)

        _import(db, user, {_NIGHTS: [export_night(_DAY)], _DAYS: [day]})

        row = _one(db, sleep_models.HealthSleep)
        assert row.resting_heart_rate == 48
        # The columns hold the wall clock, without an offset.
        assert (row.sleep_start_time_local, row.sleep_end_time_local) == (
            datetime(2026, 3, 9, 23),
            datetime(2026, 3, 10, 7),
        )

    def test_a_night_takes_its_overnight_hrv_from_its_health_status(self, db, user):
        status = export_health_status(_DAY, HRV=61.0, HR=52.0)

        _import(db, user, {_NIGHTS: [export_night(_DAY)], _STATUS: [status]})

        row = _one(db, sleep_models.HealthSleep)
        # The status's own heart rate is not the resting one.
        assert (row.overnight_hrv_ms, row.resting_heart_rate) == (Decimal("61.0"), None)

    def test_a_synced_night_keeps_what_it_has_and_gains_what_it_lacks(self, db, user):
        make_health_sleep(
            db,
            user.id,
            date=_DAY,
            source="garmin",
            total_sleep_seconds=26000,
            sleep_score_quality="GOOD",
            sleep_stages=[{"stage_type": 0, "duration_seconds": 5400}],
        )
        files = {_NIGHTS: [export_night(_DAY)], _STATUS: [export_health_status(_DAY, HRV=61.0)]}

        first = _import(db, user, files)
        second = _import(db, user, files)

        row = _one(db, sleep_models.HealthSleep)
        assert (row.total_sleep_seconds, row.sleep_score_quality, len(row.sleep_stages)) == (26000, "GOOD", 1)
        assert row.overnight_hrv_ms == Decimal("61.0")
        assert (list(first[_Kind.SLEEP].updated), first[_Kind.SLEEP].unchanged) == ([row.id], 0)
        assert (list(second[_Kind.SLEEP].updated), second[_Kind.SLEEP].unchanged) == ([], 1)

    @pytest.mark.parametrize(
        ("broken", "column"),
        [
            ({"averageRespiration": 400.0}, "avg_respiration"),
            ({"awakeCount": "2"}, "awake_count"),
            ({"avgSleepStress": True}, "avg_sleep_stress"),
            ({"spo2SleepSummary": {"averageSPO2": 12.0}}, "avg_spo2_percent"),
            ({"spo2SleepSummary": "95"}, "avg_spo2_percent"),
            ({"sleepScores": None}, "sleep_score_overall"),
            ({"napList": [{"napTimeSec": "x"}, None]}, "nap_time_seconds"),
        ],
    )
    def test_a_reading_that_cannot_be_stored_is_left_out_without_the_night(self, db, user, broken, column):
        result = _import(db, user, {_NIGHTS: [export_night(_DAY, **broken)]})

        row = _one(db, sleep_models.HealthSleep)
        assert (getattr(row, column), row.total_sleep_seconds, result[_Kind.SLEEP].skipped) == (None, 27000, 0)

    @pytest.mark.parametrize(
        ("broken", "skipped"),
        [
            # The export lists some days without a night, as an entry that says nothing else.
            ({"calendarDate": None, "deepSleepSeconds": None, "lightSleepSeconds": None, "remSleepSeconds": None}, 0),
            ({"deepSleepSeconds": 0, "lightSleepSeconds": 0, "remSleepSeconds": 0}, 0),
            ({"calendarDate": None}, 1),
            ({"sleepEndTimestampGMT": "2026-03-09T21:00:00.0"}, 1),
        ],
    )
    def test_an_entry_that_is_no_night_stores_nothing(self, db, user, broken, skipped):
        result = _import(db, user, {_NIGHTS: [export_night(_DAY, **broken)]})

        assert db.scalars(select(sleep_models.HealthSleep)).all() == []
        assert result[_Kind.SLEEP].skipped == skipped

    @pytest.mark.parametrize("start", [None, "yesterday", 5])
    def test_a_night_without_a_readable_start_keeps_the_rest(self, db, user, start):
        _import(db, user, {_NIGHTS: [export_night(_DAY, sleepStartTimestampGMT=start)]})

        row = _one(db, sleep_models.HealthSleep)
        assert (row.sleep_start_time_gmt, row.total_sleep_seconds) == (None, 27000)

    @pytest.mark.parametrize(
        ("day", "offset_hours", "start", "end"),
        [
            (date(2026, 3, 29), 0, datetime(2026, 3, 28, 22), datetime(2026, 3, 29, 7)),
            (date(2026, 10, 25), 1, datetime(2026, 10, 24, 23), datetime(2026, 10, 25, 6)),
            # Away from home: the day's own offset holds, whatever the clocks at home do.
            (date(2026, 3, 29), -5, datetime(2026, 3, 28, 17), datetime(2026, 3, 29, 1)),
        ],
        ids=["spring", "autumn", "away"],
    )
    def test_the_night_the_clocks_change_ends_at_the_new_local_time(self, db, day, offset_hours, start, end):
        user = make_user(db, height=None, timezone="Europe/Lisbon")
        files = {_NIGHTS: [export_night(day)], _DAYS: [export_summary_day(day, offset_hours=offset_hours)]}

        _import(db, user, files)

        row = _one(db, sleep_models.HealthSleep)
        assert (row.sleep_start_time_local, row.sleep_end_time_local) == (start, end)

    @pytest.mark.parametrize(
        "day",
        [
            {"wellnessStartTimeLocal": None},
            {"wellnessStartTimeLocal": "2026-03-12T00:00:00.0"},
        ],
    )
    def test_a_day_that_does_not_say_its_offset_gives_no_local_times(self, db, user, day):
        _import(db, user, {_NIGHTS: [export_night(_DAY)], _DAYS: [export_summary_day(_DAY, **day)]})

        assert _one(db, sleep_models.HealthSleep).sleep_start_time_local is None


class TestWeight:
    def test_a_weigh_in_is_stored_in_kilograms(self, db, user):
        entry = export_weigh_in(_DAY, 70500.0, bmi=21.5, bodyFat=15.2, bodyWater=60.1, boneMass=3100, muscleMass=55200)

        _import(db, user, {_BODY: [entry]})

        row = _one(db, weight_models.HealthWeight)
        assert (row.date, row.source, row.weight_kg, row.bmi) == (_DAY, "garmin", Decimal("70.50"), Decimal("21.50"))
        assert (row.body_fat_percent, row.body_water_percent) == (Decimal("15.20"), Decimal("60.10"))
        assert (row.bone_mass_kg, row.muscle_mass_kg) == (Decimal("3.10"), Decimal("55.20"))

    def test_the_last_weigh_in_of_a_day_is_the_days_and_zeros_are_no_reading(self, db, user):
        entries = [
            export_weigh_in(_DAY, 71000.0, hour=20, bodyFat=0.0, boneMass=0),
            export_weigh_in(_DAY, 70000.0, hour=7),
        ]

        result = _import(db, user, {_BODY: entries})

        row = _one(db, weight_models.HealthWeight)
        assert (row.weight_kg, row.body_fat_percent, row.bone_mass_kg) == (Decimal("71.00"), None, None)
        assert result[_Kind.WEIGHT].skipped == 0

    def test_an_entry_of_another_measure_is_no_weigh_in(self, db, user):
        entry = export_weigh_in(_DAY, 70000.0) | {"weight": None, "vo2MaxRunning": 50.0}

        result = _import(db, user, {_BODY: [entry]})

        assert (list(result[_Kind.WEIGHT].created), result[_Kind.WEIGHT].skipped) == ([], 0)

    @pytest.mark.parametrize(
        "entry",
        [
            export_weigh_in(_DAY, 0),
            export_weigh_in(_DAY, "70000"),
            export_weigh_in(_DAY, 9e9),
            export_weigh_in(_DAY, 70000.0) | {"weight": "70000"},
            export_weigh_in(_DAY, 70000.0) | {"metaData": None},
        ],
    )
    def test_a_weigh_in_that_cannot_be_stored_is_skipped(self, db, user, entry):
        result = _import(db, user, {_BODY: [entry]})

        assert db.scalars(select(weight_models.HealthWeight)).all() == []
        assert result[_Kind.WEIGHT].skipped == 1


class TestADamagedFile:
    @pytest.mark.parametrize("content", [b"", b"{", b"\xff", b'{"a": 1}', b"[" * 200_000])
    def test_costs_only_its_own_days(self, db, user, content):
        second = _DAYS.replace("2026-01-01", "2025-01-01")
        files = {
            _DAYS: content,
            second: [export_summary_day(_DAY, totalSteps=9000)],
            _BODY: [export_weigh_in(_DAY, 70000.0)],
        }

        result = _import(db, user, files)

        assert (result[_Kind.STEPS].files_failed, result[_Kind.WEIGHT].files_failed) == (1, 0)
        assert _one(db, steps_models.HealthSteps).steps == 9000
        assert _one(db, weight_models.HealthWeight).weight_kg == 70

    def test_a_health_status_that_cannot_be_read_counts_with_the_nights_it_belongs_to(self, db, user):
        result = _import(db, user, {_NIGHTS: [export_night(_DAY)], _STATUS: b"{"})

        assert result[_Kind.SLEEP].files_failed == 1
        assert _one(db, sleep_models.HealthSleep).total_sleep_seconds == 27000

    def test_a_file_over_the_size_cap_is_one_that_cannot_be_read(self, db, user):
        def refuse(_name, _max):
            raise core_exceptions.PayloadTooLargeError("too large")

        [steps] = export_health.import_export_health(user.id, refuse, [_DAYS], db)

        assert (steps.kind, steps.files_failed) == (_Kind.STEPS, 1)

    def test_files_that_list_too_much_together_are_not_all_read(self, db, user):
        # Either file is within what an import holds in memory; the two are not.
        filler = b"[" + b",".join([b"{}"] * 600_000) + b"]"
        files = {
            _DAYS.replace("2026-01-01", "2024-01-01"): filler,
            _DAYS.replace("2026-01-01", "2025-01-01"): filler,
            _DAYS: [export_summary_day(_DAY, totalSteps=9000)],
            _BODY: [export_weigh_in(_DAY, 70000.0)],
        }

        result = _import(db, user, files)

        assert (result[_Kind.STEPS].files_failed, result[_Kind.WEIGHT].files_failed) == (1, 0)
        assert _one(db, steps_models.HealthSteps).steps == 9000
        assert _one(db, weight_models.HealthWeight).weight_kg == 70


class TestTheFilesOfAnExport:
    def test_an_export_without_health_files_reports_nothing(self, db, user):
        assert _import(db, user, {"DI_CONNECT/DI-Connect-Fitness/x_summarizedActivities.json": []}) == {}

    @pytest.mark.parametrize("name", [_DAYS, _NIGHTS, _BODY, _STATUS])
    def test_its_health_files_are_recognised(self, name):
        assert export_health.is_export_health_file(name)

    @pytest.mark.parametrize(
        "name",
        [
            f"__MACOSX/{_DAYS}",
            "DI_CONNECT/DI-Connect-Wellness/._1_userBioMetrics.json",
            "DI_CONNECT/DI-Connect-Wellness/1_userBioMetricProfileData.json",
            "DI_CONNECT/DI-Connect-Aggregator/HydrationLogFile_2026-01-01_2026-04-10.json",
        ],
    )
    def test_other_files_are_not(self, name):
        assert not export_health.is_export_health_file(name)

    def test_two_users_do_not_share_days(self, db, user):
        _import(db, make_user(db), {_DAYS: [export_summary_day(_DAY, totalSteps=1)]})
        _import(db, user, {_DAYS: [export_summary_day(_DAY, totalSteps=2)]})

        rows = db.scalars(select(steps_models.HealthSteps)).all()
        assert {row.user_id: row.steps for row in rows}[user.id] == 2
        assert len({uuid.UUID(str(row.user_id)) for row in rows}) == 2
