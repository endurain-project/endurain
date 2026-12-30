"""Tests that the FIT decoder turns real and synthetic FIT files into the right recording."""

import math
import struct
from datetime import UTC, datetime, timedelta
from pathlib import Path

import fitdecode
import pytest

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_file_import.fit_decoder as fit_decoder
import modules.activities.activity_file_import.recording as recording
import modules.activities.computation as activities_computation
from tests.activities.activity_file_import import fit_files, synthetic_files

_FIXTURES = Path(__file__).parent / "fixtures"

_ENUM = 0x00
_UINT8 = 0x02
_UINT32 = 0x86
_RECORD = 20
_SESSION = 18


def _real(case: str) -> recording.Recording:
    (path,) = (_FIXTURES / case).glob("*.fit")
    return fit_decoder.decode_fit(str(path))


def _synthetic(name: str, tmp_path: Path) -> recording.Recording:
    path = tmp_path / f"{name}.fit"
    path.write_bytes(synthetic_files.CASES[f"fit/{name}.fit"]())
    return fit_decoder.decode_fit(str(path))


def _decode(tmp_path: Path, content: bytes) -> recording.Recording:
    path = tmp_path / "file.fit"
    path.write_bytes(content)
    return fit_decoder.decode_fit(str(path))


_T0 = datetime(2024, 5, 1, 8, 0, tzinfo=UTC)


class TestRealFiles:
    def test_triathlon_has_five_sessions_with_each_record_and_lap_once(self):
        path = next((_FIXTURES / "triathlon").glob("*.fit"))
        timed_records = sum(
            1
            for frame in fitdecode.FitReader(str(path))
            if isinstance(frame, fitdecode.FitDataMessage)
            and frame.name == "record"
            and isinstance(frame.get_value("timestamp", fallback=None), datetime)
        )
        result = fit_decoder.decode_fit(str(path))

        assert [session.sport for session in result.sessions] == [
            "open_water",
            "transition",
            "cycling",
            "transition",
            "running",
        ]
        # The run's device session ends at 12:42:36.458; the two records written after it belong to no session.
        assert sum(len(session.samples) for session in result.sessions) == timed_records - 2
        assert [len(session.laps) for session in result.sessions] == [1, 1, 2, 1, 4]
        assert sum(len(session.laps) for session in result.sessions) == 9
        starts = [session.start_time for session in result.sessions]
        assert starts == sorted(starts)
        for session, end in zip(result.sessions, [*starts[1:], None], strict=True):
            assert all(session.start_time <= moment for moment in session.samples.time)
            assert all(end is None or moment < end for moment in session.samples.time)
            assert all(
                lap.start_time >= session.start_time and (end is None or lap.start_time < end) for lap in session.laps
            )

    def test_triathlon_split_summaries_follow_the_leg_they_precede(self):
        result = _real("triathlon")

        assert [len(session.split_summaries) for session in result.sessions] == [0, 0, 0, 0, 3]

    @pytest.mark.parametrize("case", ["indoor_ride", "treadmill_run"])
    def test_indoor_files_carry_distance_and_speed(self, case):
        (session,) = _real(case).sessions

        assert any(value for value in session.samples.distance)
        assert any(value for value in session.samples.speed)
        assert session.summary.distance

    def test_pool_swim_keeps_every_length_in_its_session(self):
        (session,) = _real("pool_swim").sessions

        assert len(session.lengths) == 68
        assert sum(length.length_type == "active" for length in session.lengths) == 63
        assert sum(length.length_type == "idle" for length in session.lengths) == 5
        assert (session.summary.pool_length, session.summary.pool_length_unit) == (25.0, "metric")

    @pytest.mark.parametrize("case", ["strength", "hiit"])
    def test_strength_files_carry_sets(self, case):
        (session,) = _real(case).sessions

        assert session.sets

    def test_outdoor_ride_pauses_pair_each_timer_stop_with_its_restart(self):
        (session,) = _real("outdoor_ride").sessions

        assert [(pause.start.time().isoformat(), pause.end.time().isoformat()) for pause in session.pauses] == [
            ("08:50:55", "08:52:02"),
            ("09:38:36", "09:38:49"),
        ]

    def test_outdoor_run_carries_its_workout_step(self):
        result = _real("outdoor_run")

        assert result.sessions[0].workout_steps
        assert result.name == "Base"
        assert result.manufacturer == "garmin"
        assert result.local_time_offset == 3600
        assert result.device_time_offset == 3600


class TestSyntheticFiles:
    def test_a_developer_field_fills_the_power_channel(self, tmp_path):
        (session,) = _synthetic("stryd_developer_power", tmp_path).sessions

        assert session.samples.power[0] == 240
        assert session.samples.power[1] == 241
        assert all(value is not None for value in session.samples.power)

    def test_the_boundary_record_and_lap_go_to_the_second_session_only(self, tmp_path):
        first, second = _synthetic("multisport_boundary", tmp_path).sessions

        boundary = second.start_time
        assert boundary not in first.samples.time
        assert second.samples.time[0] == boundary
        assert [lap.start_time for lap in first.laps] == [first.start_time]
        assert [lap.start_time for lap in second.laps] == [boundary]

    def test_each_pool_session_has_only_its_own_lengths(self, tmp_path):
        first, second = _synthetic("two_pool_sessions", tmp_path).sessions

        assert len(first.lengths) == len(second.lengths) == 4
        assert all(length.start_time < second.start_time for length in first.lengths if length.start_time)
        assert all(length.start_time >= second.start_time for length in second.lengths if length.start_time)

    def test_a_length_without_timer_time_decodes_with_none(self, tmp_path):
        (session,) = _synthetic("lap_swim_missing_length_time", tmp_path).sessions

        assert len(session.lengths) == 3
        assert sum(length.total_timer_time is None for length in session.lengths) == 1

    def test_a_record_without_timestamp_is_skipped(self, tmp_path):
        (session,) = _synthetic("record_without_timestamp", tmp_path).sessions

        assert len(session.samples) == 60

    def test_records_on_an_unset_clock_are_skipped(self, tmp_path):
        records = [
            fit_files.raw_message(_RECORD, [(253, _UINT32, 5_000 + second), (3, _UINT8, 140)], local_type=2)
            for second in range(5)
        ]
        start = datetime(2026, 6, 20, 8, 0, 0, tzinfo=UTC)
        good = fit_files.message("record", 1, timestamp=start, heart_rate=150)
        session = fit_files.message("session", 3, timestamp=start, start_time=start, total_elapsed_time=1, sport=1)

        result = _decode(tmp_path, fit_files.fit_file(*records, good, session))

        assert len(result.sessions[0].samples) == 1

    def test_a_session_on_an_unset_clock_is_refused(self, tmp_path):
        with pytest.raises(core_exceptions.InvalidInputError, match="A FIT session has no start time"):
            _synthetic("unset_clock", tmp_path)

    def test_a_session_without_start_time_is_refused(self, tmp_path):
        with pytest.raises(core_exceptions.InvalidInputError, match="A FIT session has no start time"):
            _synthetic("session_without_start_time", tmp_path)

    def test_records_without_a_session_are_refused(self, tmp_path):
        with pytest.raises(core_exceptions.InvalidInputError, match="The FIT file has no session"):
            _synthetic("no_session", tmp_path)

    def test_many_sessions_decode_as_many_sessions(self, tmp_path):
        assert len(_synthetic("many_sessions", tmp_path).sessions) == 12

    @pytest.mark.parametrize(("name", "sport"), [("padel", "padel"), ("hiit", "hiit")])
    def test_sport_resolves_by_name(self, tmp_path, name, sport):
        (session,) = _synthetic(name, tmp_path).sessions

        assert session.sport == sport

    def test_a_ride_decodes_every_record_and_its_summary(self, tmp_path):
        (session,) = _synthetic("ride_power_pauses", tmp_path).sessions

        assert len(session.samples) == 240
        assert session.summary.total_timer_time is not None

    def test_a_session_without_timer_time_keeps_none(self, tmp_path):
        start = datetime(2026, 6, 20, 8, 0, 0, tzinfo=UTC)
        session = fit_files.message(
            "session", 3, timestamp=start + timedelta(seconds=60), start_time=start, total_elapsed_time=60, sport=1
        )

        (decoded,) = _decode(tmp_path, fit_files.fit_file(session)).sessions

        assert decoded.summary.total_timer_time is None
        assert decoded.summary.total_elapsed_time == 60

    def test_a_session_with_a_zero_elapsed_time_keeps_the_records_after_its_start(self, tmp_path):
        start = datetime(2026, 6, 20, 8, 0, 0, tzinfo=UTC)
        records = [
            fit_files.message("record", 1, timestamp=start + timedelta(seconds=second), heart_rate=150)
            for second in range(5)
        ]
        session = fit_files.message("session", 3, timestamp=start, start_time=start, total_elapsed_time=0, sport=1)

        (decoded,) = _decode(tmp_path, fit_files.fit_file(*records, session)).sessions

        assert len(decoded.samples) == 5


class TestFileLimits:
    def test_a_file_past_the_sample_limit_is_refused(self, tmp_path, monkeypatch):
        monkeypatch.setattr(recording, "MAX_SAMPLES_PER_FILE", 10)

        with pytest.raises(core_exceptions.InvalidInputError, match="more than 10 samples"):
            _synthetic("gps_spike", tmp_path)

    def test_a_file_past_the_session_limit_is_refused(self, tmp_path, monkeypatch):
        monkeypatch.setattr(recording, "MAX_SESSIONS_PER_FILE", 3)

        with pytest.raises(core_exceptions.InvalidInputError, match="more than 3 sessions"):
            _synthetic("many_sessions", tmp_path)


class TestRecordCountLimits:
    """A file whose repeating non-sample records pass a limit is refused as it is read, not after they are held."""

    @pytest.mark.parametrize(
        ("limit", "label", "build"),
        [
            (
                "MAX_WORKOUT_STEPS_PER_FILE",
                "workout steps",
                lambda: fit_files.message("workout_step", 1, message_index=0),
            ),
            (
                "MAX_TIMER_EVENTS_PER_FILE",
                "timer events",
                lambda: fit_files.message("event", 2, event=0, event_type=0, timestamp=_T0),
            ),
            (
                "MAX_EXERCISE_TITLES_PER_FILE",
                "exercise titles",
                lambda: fit_files.message(
                    "exercise_title", 3, exercise_category=1, exercise_name=2, wkt_step_name="Squat"
                ),
            ),
            (
                "MAX_SPLIT_SUMMARIES_PER_FILE",
                "split summaries",
                lambda: fit_files.message("split_summary", 4, split_type=1, total_timer_time=10),
            ),
        ],
    )
    def test_a_file_past_the_limit_is_refused(self, tmp_path, monkeypatch, limit, label, build):
        monkeypatch.setattr(recording, limit, 2)
        session = fit_files.message(
            "session", 0, timestamp=_T0 + timedelta(seconds=60), start_time=_T0, total_elapsed_time=60, sport=1
        )

        with pytest.raises(core_exceptions.InvalidInputError, match=f"more than 2 {label}"):
            _decode(tmp_path, fit_files.fit_file(session, build(), build(), build()))


class TestDamagedFiles:
    def test_a_truncated_file_is_refused(self, tmp_path):
        content = fit_files.damaged_fit_file(fit_files.message("workout", wkt_name="x"), truncate=6)

        with pytest.raises(core_exceptions.InvalidInputError, match="Can't parse FIT file"):
            _decode(tmp_path, content)

    def test_a_file_that_ends_inside_a_longer_header_is_refused(self, tmp_path):
        content = bytearray(fit_files.fit_file(fit_files.message("workout", wkt_name="x")))
        content[0] = 15  # a 15-byte header, whose CRC the file ends before

        with pytest.raises(core_exceptions.InvalidInputError, match="Can't parse FIT file"):
            _decode(tmp_path, bytes(content[:15]))

    def test_a_wrong_footer_crc_is_tolerated(self, tmp_path):
        start = datetime(2026, 6, 20, 8, 0, 0, tzinfo=UTC)
        session = fit_files.message("session", 3, timestamp=start, start_time=start, total_elapsed_time=1, sport=1)

        with pytest.warns(UserWarning):
            result = _decode(tmp_path, fit_files.damaged_fit_file(session, corrupt_crc=True))

        assert len(result.sessions) == 1

    @pytest.mark.parametrize(
        ("global_number", "field_number", "base_type", "value"),
        [
            (_RECORD, 253, 0x8F, 2**62),  # date_time written as a uint64
            (_RECORD, 253, 0x89, 1e300),  # date_time written as a float64
            (34, 5, 0x8F, 2**62),  # local_date_time written as a uint64
        ],
    )
    def test_a_time_the_format_cannot_hold_is_refused(self, tmp_path, global_number, field_number, base_type, value):
        content = fit_files.fit_file(
            fit_files.raw_message(global_number, [(field_number, base_type, value)], local_type=2), _session_message()
        )

        with pytest.raises(core_exceptions.InvalidInputError, match="time the FIT format cannot hold"):
            _decode(tmp_path, content)


_UINT16 = 0x84
_STRING = 0x07
_LAP = 19
_FILE_ID = 0
_EXERCISE_TITLE = 264
_T0 = datetime(2026, 6, 20, 8, 0, 0, tzinfo=UTC)


def _fit_second(moment: datetime) -> int:
    return int((moment - fit_files._FIT_EPOCH).total_seconds())


def _session_message(local_type: int = 3) -> bytes:
    return fit_files.message(
        "session", local_type, timestamp=_T0, start_time=_T0, total_elapsed_time=60, total_timer_time=60, sport=1
    )


class _MockFrame:
    """Minimal stand-in for a fitdecode data message with decoded values."""

    def __init__(self, **values):
        self._values = values

    def get_value(self, key, default=None):
        return self._values.get(key, default)


class _RaisingFrame:
    """Frame whose get_value always raises KeyError (unknown field)."""

    def get_value(self, key):
        raise KeyError(key)


class _RawFrame:
    """Frame exposing get_raw_value, mimicking fitdecode raw field access."""

    def __init__(self, **values):
        self._values = values

    def get_raw_value(self, key):
        if key not in self._values:
            raise KeyError(key)
        return self._values[key]


class _ExerciseTitleFrame:
    """Frame exposing both get_value and get_raw_value over one field dict, like fitdecode."""

    name = "exercise_title"

    def __init__(self, **values):
        self._values = values

    def get_value(self, key):
        return self._values.get(key)

    def get_raw_value(self, key):
        return self._values.get(key)


class TestManufacturerAndProduct:
    def test_numeric_manufacturer_and_product_are_stringified(self, tmp_path):
        # Some devices (e.g. Amazfit/Zepp) report an unmapped numeric manufacturer id rather than a name.
        file_id = fit_files.raw_message(_FILE_ID, [(1, _UINT16, 339), (2, _UINT16, 4567)], local_type=2)

        result = _decode(tmp_path, fit_files.fit_file(file_id, _session_message()))

        assert result.manufacturer == "339"
        assert result.product == "4567"

    def test_missing_manufacturer_and_product_stay_none(self, tmp_path):
        result = _decode(tmp_path, fit_files.fit_file(_session_message()))

        assert result.manufacturer is None
        assert result.product is None


_DEVICE_INFO = 23
_HEART_RATE_SOURCE = activity_constants.HeartRateSource

#: A ``device_info`` message's raw (source_type, device_type), None being the invalid value.
_ANT_HEART_RATE = (1, 120)
_ANT_POWER = (1, 11)
_BLE_HEART_RATE = (3, 1)
_BLE_UNREADABLE = (3, None)
_BLE_UNKNOWN = (3, 99)
_WATCH_OPTICAL = (5, 10)
_WATCH_GPS = (5, 0)


def _device_infos(*batches: list[tuple[int | None, int | None]]) -> list[bytes]:
    """Encode batches of ``device_info`` messages, each batch on its own timestamp, a second after the last."""
    return [
        fit_files.raw_message(
            _DEVICE_INFO,
            [
                (253, _UINT32, _fit_second(_T0) + second),
                (0, _UINT8, index),
                (1, _UINT8, device_type),
                (25, _ENUM, source_type),
            ],
        )
        for second, batch in enumerate(batches)
        for index, (source_type, device_type) in enumerate(batch)
    ]


class TestHeartRateSource:
    """The heart-rate sensors a file's ``device_info`` batches name."""

    @staticmethod
    def _source(tmp_path, *messages):
        return _decode(tmp_path, fit_files.fit_file(*messages, _session_message())).heart_rate_source

    @pytest.mark.parametrize(
        ("batches", "expected"),
        [
            pytest.param([[_ANT_HEART_RATE]] * 2, _HEART_RATE_SOURCE.EXTERNAL, id="external alone"),
            pytest.param([[_BLE_HEART_RATE]] * 2, _HEART_RATE_SOURCE.EXTERNAL, id="bluetooth"),
            pytest.param([[_WATCH_OPTICAL]] * 2, _HEART_RATE_SOURCE.WRIST, id="wrist alone"),
            pytest.param(
                [[_ANT_HEART_RATE, _WATCH_OPTICAL]] * 2, _HEART_RATE_SOURCE.EXTERNAL, id="both, external first"
            ),
            pytest.param([[_WATCH_OPTICAL, _ANT_HEART_RATE]] * 2, _HEART_RATE_SOURCE.EXTERNAL, id="both, wrist first"),
            pytest.param(
                [[_ANT_HEART_RATE, _WATCH_OPTICAL], [_WATCH_OPTICAL]],
                _HEART_RATE_SOURCE.MIXED,
                id="external then wrist",
            ),
            pytest.param(
                [[_WATCH_OPTICAL], [_WATCH_OPTICAL, _ANT_HEART_RATE]],
                _HEART_RATE_SOURCE.MIXED,
                id="wrist then external",
            ),
            pytest.param(
                [[_ANT_HEART_RATE], [_WATCH_GPS, _ANT_POWER], [_ANT_HEART_RATE]],
                _HEART_RATE_SOURCE.EXTERNAL,
                id="a batch without a heart-rate sensor between external ones",
            ),
            pytest.param(
                [[_WATCH_OPTICAL], [_WATCH_GPS, _ANT_POWER], [_WATCH_OPTICAL]],
                _HEART_RATE_SOURCE.WRIST,
                id="a batch without a heart-rate sensor between wrist ones",
            ),
            pytest.param([[_BLE_UNREADABLE]], None, id="bluetooth of an unreadable type"),
            pytest.param([[_BLE_UNKNOWN]], None, id="bluetooth of a type the profile does not name"),
            pytest.param(
                [[_BLE_UNREADABLE, _WATCH_OPTICAL]], _HEART_RATE_SOURCE.WRIST, id="an unreadable type beside the wrist"
            ),
            pytest.param([[(None, 120)]], None, id="a type without its source"),
            pytest.param([[_WATCH_GPS, _ANT_POWER]], None, id="no heart-rate sensor"),
            pytest.param([], None, id="no device_info"),
        ],
    )
    def test_the_batches_give_the_source(self, tmp_path, batches, expected):
        assert self._source(tmp_path, *_device_infos(*batches)) is expected

    def test_a_message_without_a_timestamp_belongs_to_the_batch_before_it(self, tmp_path):
        untimed = fit_files.raw_message(_DEVICE_INFO, [(1, _UINT8, 10), (25, _ENUM, 5)])

        assert self._source(tmp_path, *_device_infos([_ANT_HEART_RATE]), untimed) is _HEART_RATE_SOURCE.EXTERNAL

    def test_messages_without_any_timestamp_still_name_the_sensor(self, tmp_path):
        untimed = fit_files.raw_message(_DEVICE_INFO, [(1, _UINT8, 10), (25, _ENUM, 5)])

        assert self._source(tmp_path, untimed) is _HEART_RATE_SOURCE.WRIST

    def test_types_written_as_arrays_name_nothing(self, tmp_path):
        arrays = fit_files.raw_message(_DEVICE_INFO, [(1, _UINT8, (120, 120)), (25, _ENUM, (1, 1))])

        assert self._source(tmp_path, arrays) is None

    def test_a_message_without_any_known_field_names_nothing(self, tmp_path):
        assert self._source(tmp_path, fit_files.raw_message(_DEVICE_INFO, [(0, _UINT8, 0)])) is None


class TestSportResolution:
    """resolve_sport maps a frame's sport and sub sport to the activity type name."""

    @staticmethod
    def _sport(sport="running", sub_sport=None):
        return fit_decoder.resolve_sport(_MockFrame(sport=sport, sub_sport=sub_sport))

    def test_cycling_indoor_cycling_is_not_flattened(self):
        assert self._sport("cycling", "indoor_cycling") == "indoor_cycling"

    def test_cycling_virtual_activity_is_virtual_ride(self):
        assert self._sport("cycling", "virtual_activity") == "virtual_ride"

    def test_running_virtual_activity_is_virtual_run(self):
        """Regression for #939: a Zwift run."""
        assert self._sport("running", "virtual_activity") == "virtual_run"

    def test_cycling_commuting_is_commuting_ride(self):
        assert self._sport("cycling", "commuting") == "commuting_ride"

    def test_cycling_mixed_surface_is_mixed_surface_ride(self):
        assert self._sport("cycling", "mixed_surface") == "mixed_surface_ride"

    def test_cycling_generic_sub_sport_keeps_the_sport(self):
        assert self._sport("cycling", "generic") == "cycling"

    def test_cycling_without_sub_sport_keeps_the_sport(self):
        assert self._sport("cycling", None) == "cycling"

    def test_running_indoor_running_takes_the_sub_sport(self):
        assert self._sport("running", "indoor_running") == "indoor_running"

    def test_running_generic_sub_sport_keeps_the_sport(self):
        assert self._sport("running", "generic") == "running"

    def test_running_treadmill_takes_the_sub_sport(self):
        assert self._sport("running", "treadmill") == "treadmill"

    def test_generic_with_breathing_is_hiit(self):
        assert self._sport("generic", "breathing") == "hiit"

    def test_unknown_sub_sport_keeps_the_sport(self):
        assert self._sport("running", "ultramarathon") == "running"

    def test_running_street_sub_sport_keeps_the_sport(self):
        """Regression for #866."""
        assert self._sport("running", "street") == "running"

    # A sub sport several sports share names a type of one of them only (#935).

    @pytest.mark.parametrize(
        ("sport", "sub_sport", "expected"),
        [
            ("running", "trail", "trail"),
            ("hiking", "trail", "hiking"),
            ("hiking", "mountain", "hiking"),
            ("running", "road", "running"),
            ("walking", "trail", "walking"),
            ("cycling", "mountain", "mountain"),
            ("swimming", "open_water", "open_water"),
        ],
    )
    def test_a_shared_sub_sport_refines_only_a_sport_of_its_own(self, sport, sub_sport, expected):
        assert self._sport(sport, sub_sport) == expected

    def test_a_sport_without_a_type_of_its_own_takes_the_sub_sport(self):
        assert self._sport("training", "yoga") == "yoga"

    def test_a_sport_the_profile_does_not_name_takes_the_sub_sport(self):
        assert self._sport(70, "trail") == "trail"

    def test_a_sport_whose_type_belongs_to_no_sport_takes_the_sub_sport(self):
        assert self._sport("tennis", "pickleball") == "pickleball"

    @pytest.mark.parametrize(
        ("sport", "sub_sport", "expected"),
        [
            ("cross_country_skiing", "generic", activity_constants.ActivityType.NORDIC_SKI),
            ("cross_country_skiing", "skate_skiing", activity_constants.ActivityType.NORDIC_SKI),
            ("training", "skate_skiing", activity_constants.ActivityType.NORDIC_SKI),
            ("ice_skating", "generic", activity_constants.ActivityType.ICE_SKATE),
            ("snowboarding", "generic", activity_constants.ActivityType.SNOWBOARD),
            ("e_biking", "generic", activity_constants.ActivityType.EBIKE_RIDE),
            ("e_biking", "e_bike_mountain", activity_constants.ActivityType.EBIKE_MOUNTAIN_RIDE),
            ("racket", "table_tennis", activity_constants.ActivityType.TABLE_TENNIS),
            ("kitesurfing", "generic", activity_constants.ActivityType.KITESURF),
        ],
    )
    def test_a_profile_name_resolves_to_its_activity_type(self, sport, sub_sport, expected):
        """Regression for #1000 and #1002."""
        assert activity_constants.define_activity_type(self._sport(sport, sub_sport)) == expected.stored

    def test_a_frame_without_sport_is_a_workout(self):
        assert fit_decoder.resolve_sport(_MockFrame()) == "Workout"


class TestSessionSummary:
    def test_zero_workout_rpe_is_unset(self, tmp_path):
        """Polar writes workout_rpe=0 when no RPE was entered (#820); it is decoded as None."""
        session = fit_files.raw_message(
            _SESSION,
            [(253, _UINT32, _fit_second(_T0)), (2, _UINT32, _fit_second(_T0)), (193, _UINT16, 0)],
            local_type=2,
        )

        (decoded,) = _decode(tmp_path, fit_files.fit_file(session)).sessions

        assert decoded.summary.workout_rpe is None


class TestGetValueFromFrame:
    def test_genuine_zero_survives(self):
        """A real 0 (e.g. 0 m ascent) is returned, not replaced by the default."""
        assert fit_decoder.get_value_from_frame(_MockFrame(total_ascent=0), "total_ascent", 99) == 0

    def test_none_falls_back_to_default(self):
        assert fit_decoder.get_value_from_frame(_MockFrame(total_ascent=None), "total_ascent", 99) == 99

    def test_present_value_returned(self):
        assert fit_decoder.get_value_from_frame(_MockFrame(avg_power=210), "avg_power") == 210

    def test_keyerror_falls_back_to_default(self):
        assert fit_decoder.get_value_from_frame(_RaisingFrame(), "missing", "d") == "d"


class TestWorkoutStepsPerSession:
    """A workout step belongs to the session whose laps the device recorded it in."""

    @staticmethod
    def _decode_two_sessions(tmp_path, lap_steps):
        second = _T0 + timedelta(minutes=10)
        steps = [
            fit_files.raw_message(27, [(254, _UINT16, index)], local_type=1, with_definition=index == 0)
            for index in range(3)
        ]
        laps = [
            fit_files.raw_message(
                _LAP,
                [
                    (253, _UINT32, _fit_second(start) + 60),
                    (2, _UINT32, _fit_second(start)),
                    (7, _UINT32, 60_000),
                    (71, _UINT16, step),
                ],
                local_type=2,
                with_definition=i == 0,
            )
            for i, (start, step) in enumerate(zip((_T0, second), lap_steps, strict=True))
        ]
        sessions = [
            fit_files.message("session", 3, timestamp=start, start_time=start, total_elapsed_time=60, sport=1)
            for start in (_T0, second)
        ]
        return _decode(tmp_path, fit_files.fit_file(*steps, *laps, *sessions)).sessions

    def test_each_session_gets_the_steps_its_laps_reference(self, tmp_path):
        first, second = self._decode_two_sessions(tmp_path, (0, 1))

        assert [step.message_index for step in first.workout_steps] == [0, 2]
        assert [step.message_index for step in second.workout_steps] == [1]

    def test_a_step_no_lap_references_stays_with_the_first_session(self, tmp_path):
        first, second = self._decode_two_sessions(tmp_path, (0, 0))

        assert [step.message_index for step in first.workout_steps] == [0, 1, 2]
        assert second.workout_steps == ()


class TestRecordPosition:
    """A record keeps its position only when both coordinates are a place on Earth."""

    @staticmethod
    def _position(tmp_path, *fields):
        seconds = [_fit_second(_T0), _fit_second(_T0) + 1]
        records = [
            fit_files.raw_message(_RECORD, [(253, _UINT32, second), *fields], local_type=2, with_definition=i == 0)
            for i, second in enumerate(seconds)
        ]
        (session,) = _decode(tmp_path, fit_files.fit_file(*records, _session_message())).sessions
        return session.samples.lat[0], session.samples.lon[0]

    def test_a_position_past_the_poles_or_the_antimeridian_is_dropped_and_the_file_kept(self, tmp_path):
        assert self._position(tmp_path, (0, 0x89, 1e300), (1, 0x89, 1e300)) == (None, None)

    def test_a_position_with_one_coordinate_is_dropped(self, tmp_path):
        assert self._position(tmp_path, (0, 0x85, round(41 * 2**31 / 180))) == (None, None)

    def test_a_real_position_is_converted_to_degrees(self, tmp_path):
        lat, lon = self._position(tmp_path, (0, 0x85, round(41 * 2**31 / 180)), (1, 0x85, round(-8 * 2**31 / 180)))

        assert (lat, lon) == (pytest.approx(41.0), pytest.approx(-8.0))


class TestRecordCadence:
    """A record's fractional cadence is folded into its cadence sample."""

    @staticmethod
    def _cadence(tmp_path, cadence=None, fraction=None):
        fields = [(253, _UINT32, _fit_second(_T0))]
        if cadence is not None:
            fields.append((4, _UINT8, cadence))
        if fraction is not None:
            fields.append((53, _UINT8, round(fraction * 128)))
        record = fit_files.raw_message(_RECORD, fields, local_type=2)
        (session,) = _decode(tmp_path, fit_files.fit_file(record, _session_message())).sessions
        return session.samples.cadence[0]

    def test_folds_the_fraction(self, tmp_path):
        assert self._cadence(tmp_path, cadence=85, fraction=0.5) == 85.5

    def test_keeps_cadence_without_a_fraction(self, tmp_path):
        assert self._cadence(tmp_path, cadence=85) == 85

    def test_missing_cadence_stays_none(self, tmp_path):
        assert self._cadence(tmp_path, fraction=0.5) is None

    def test_step_cadence_doubles_the_folded_fraction(self, tmp_path):
        assert activities_computation.double_step_cadence(self._cadence(tmp_path, cadence=85, fraction=0.5)) == 171


class TestLapSpeed:
    """A lap reads its enhanced speed fields before the legacy ones."""

    @staticmethod
    def _lap(tmp_path, fields):
        lap = fit_files.raw_message(
            _LAP, [(253, _UINT32, _fit_second(_T0)), (2, _UINT32, _fit_second(_T0)), *fields], local_type=2
        )
        (session,) = _decode(tmp_path, fit_files.fit_file(lap, _session_message())).sessions
        (decoded,) = session.laps
        return decoded

    def test_enhanced_speed_is_preferred(self, tmp_path):
        lap = self._lap(
            tmp_path, [(110, _UINT32, 4000), (111, _UINT32, 5000), (13, _UINT16, 1000), (14, _UINT16, 2000)]
        )

        assert lap.avg_speed == 4.0
        assert lap.max_speed == 5.0

    def test_falls_back_to_legacy_speed(self, tmp_path):
        lap = self._lap(tmp_path, [(13, _UINT16, 2500), (14, _UINT16, 5000)])

        assert lap.avg_speed == 2.5
        assert lap.max_speed == 5.0

    def test_no_speed_fields_leave_none(self, tmp_path):
        lap = self._lap(tmp_path, [(9, _UINT32, 100_000), (8, _UINT32, 250_000)])

        assert lap.avg_speed is None
        assert lap.max_speed is None
        assert lap.total_distance == 1000
        assert lap.total_timer_time == 250


class TestParseFrameActivity:
    """parse_frame_activity derives the UTC offset from local_timestamp - timestamp."""

    def test_returns_positive_offset(self):
        frame = _RawFrame(timestamp=1_000_000, local_timestamp=1_007_200)
        assert fit_decoder.parse_frame_activity(frame) == 7200

    def test_returns_negative_offset(self):
        frame = _RawFrame(timestamp=1_000_000, local_timestamp=982_000)
        assert fit_decoder.parse_frame_activity(frame) == -18_000

    def test_none_when_local_timestamp_missing(self):
        assert fit_decoder.parse_frame_activity(_RawFrame(timestamp=1_000_000)) is None

    def test_none_when_timestamp_missing(self):
        assert fit_decoder.parse_frame_activity(_RawFrame(local_timestamp=1_000_000)) is None

    def test_none_when_offset_beyond_utc_plus_14(self):
        frame = _RawFrame(timestamp=1_000_000, local_timestamp=1_000_000 + 15 * 3600)
        assert fit_decoder.parse_frame_activity(frame) is None

    def test_none_when_offset_beyond_utc_minus_12(self):
        frame = _RawFrame(timestamp=1_000_000, local_timestamp=1_000_000 - 13 * 3600)
        assert fit_decoder.parse_frame_activity(frame) is None

    def test_accepts_utc_plus_14_boundary(self):
        frame = _RawFrame(timestamp=1_000_000, local_timestamp=1_000_000 + 14 * 3600)
        assert fit_decoder.parse_frame_activity(frame) == 14 * 3600

    def test_an_activity_message_sets_the_recording_local_offset(self, tmp_path):
        activity = fit_files.message("activity", 2, timestamp=_T0, local_timestamp=_T0 + timedelta(hours=2))

        result = _decode(tmp_path, fit_files.fit_file(activity, _session_message()))

        assert result.local_time_offset == 7200


class TestMultisportActivityMessage:
    """The FIT activity message says whether the file is one multisport activity and what its whole timer reads."""

    def test_the_triathlon_file_is_multisport_with_the_devices_whole_timer(self):
        result = _real("triathlon")

        assert result.multisport is True
        assert result.timer_time == pytest.approx(2302.548)

    def test_an_auto_multi_sport_activity_message_marks_the_recording(self, tmp_path):
        activity = fit_files.message("activity", 2, timestamp=_T0, type=1, num_sessions=2, total_timer_time=120.5)

        result = _decode(tmp_path, fit_files.fit_file(activity, _session_message()))

        assert result.multisport is True
        assert result.timer_time == pytest.approx(120.5)

    def test_a_manual_activity_message_is_not_multisport(self, tmp_path):
        activity = fit_files.message("activity", 2, timestamp=_T0, type=0, num_sessions=2, total_timer_time=120)

        result = _decode(tmp_path, fit_files.fit_file(activity, _session_message()))

        assert result.multisport is False
        assert result.timer_time == pytest.approx(120)

    def test_a_file_without_an_activity_message_has_neither(self, tmp_path):
        result = _decode(tmp_path, fit_files.fit_file(_session_message()))

        assert result.multisport is False
        assert result.timer_time is None


class TestMalformedFitFile:
    """A file that is not a valid FIT is the uploader's fault, so retrying the job cannot help.

    A record without its timestamp is skipped (``TestSyntheticFiles.test_a_record_without_timestamp_is_skipped``),
    and a truncated file is refused (``TestDamagedFiles.test_a_truncated_file_is_refused``).
    """

    def test_garbage_is_rejected_as_invalid_input(self, tmp_path):
        with pytest.raises(core_exceptions.InvalidInputError, match="Can't parse FIT file"):
            _decode(tmp_path, b"\x00" * 40)

    def test_a_file_that_cannot_be_opened_stays_a_processing_error(self, tmp_path):
        with pytest.raises(core_exceptions.ProcessingError):
            fit_decoder.decode_fit(str(tmp_path / "missing.fit"))


class TestParseFrameExerciseTitle:
    """parse_frame_exercise_title returns a title only when the step name and both codes are present."""

    def test_normal_frame_returns_title(self):
        frame = _ExerciseTitleFrame(wkt_step_name="Bench Press", exercise_category=0, exercise_name=5)
        title = fit_decoder.parse_frame_exercise_title(frame)
        assert title.name == "Bench Press"
        assert title.exercise_category == 0
        assert title.exercise_name == 5

    def test_missing_name_returns_none(self):
        frame = _ExerciseTitleFrame(exercise_category=1, exercise_name=2)
        assert fit_decoder.parse_frame_exercise_title(frame) is None

    def test_blank_name_returns_none(self):
        frame = _ExerciseTitleFrame(wkt_step_name="   ", exercise_category=1, exercise_name=2)
        assert fit_decoder.parse_frame_exercise_title(frame) is None

    def test_missing_category_returns_none(self):
        frame = _ExerciseTitleFrame(wkt_step_name="Press", exercise_name=2)
        assert fit_decoder.parse_frame_exercise_title(frame) is None

    def test_missing_exercise_name_returns_none(self):
        frame = _ExerciseTitleFrame(wkt_step_name="Press", exercise_category=1)
        assert fit_decoder.parse_frame_exercise_title(frame) is None

    def test_category_zero_with_name_keeps_zero(self):
        frame = _ExerciseTitleFrame(wkt_step_name="Press", exercise_category=0, exercise_name=7)
        title = fit_decoder.parse_frame_exercise_title(frame)
        assert title.exercise_category == 0
        assert title.exercise_name == 7


class TestParseFrameWorkoutStep:
    """parse_frame_workout_step keeps the FIT exercise codes so the step resolves its exercise title."""

    def test_exercise_name_zero_keeps_zero(self):
        frame = _ExerciseTitleFrame(duration_type="reps", exercise_category=28, exercise_name=0)
        step = fit_decoder.parse_frame_workout_step(frame)
        assert step.exercise_category == 28
        assert step.exercise_name == 0

    def test_missing_exercise_name_is_none(self):
        frame = _ExerciseTitleFrame(duration_type="reps", exercise_category=28)
        assert fit_decoder.parse_frame_workout_step(frame).exercise_name is None

    def test_unnamed_target_type_is_none(self):
        frame = _ExerciseTitleFrame(duration_type="time", target_type=24, target_value=5)
        step = fit_decoder.parse_frame_workout_step(frame)
        assert step.target_type is None
        assert step.duration_type == "time"

    def test_unnamed_duration_type_is_none(self):
        frame = _ExerciseTitleFrame(duration_type=99, target_type="heart_rate")
        step = fit_decoder.parse_frame_workout_step(frame)
        assert step.duration_type is None
        assert step.target_type == "heart_rate"


_WORKOUT_STEP = 27


class TestWorkoutStepNames:
    """A workout step takes its own name, else the exercise title with its code pair; never the title's index."""

    @staticmethod
    def _step(index: int, *fields) -> bytes:
        return fit_files.raw_message(_WORKOUT_STEP, [(254, _UINT16, index), *fields], local_type=4)

    @staticmethod
    def _title(index: int, category: int, name: int, text: str) -> bytes:
        return fit_files.raw_message(
            _EXERCISE_TITLE,
            [(254, _UINT16, index), (0, _UINT16, category), (1, _UINT16, name), (2, _STRING, text)],
            local_type=2,
        )

    @staticmethod
    def _codes(category: int, name: int):
        return [(10, _UINT16, category), (11, _UINT16, name)]

    def _steps(self, tmp_path, *messages: bytes):
        (session,) = _decode(tmp_path, fit_files.fit_file(*messages, _session_message())).sessions
        return session.workout_steps

    def test_a_step_takes_the_title_with_its_code_pair_not_the_title_at_its_index(self, tmp_path):
        steps = self._steps(
            tmp_path,
            self._step(0, *self._codes(28, 61)),
            self._step(1, *self._codes(6, 0)),
            self._title(0, 6, 0, "Bicycle Crunch"),
            self._title(1, 28, 61, "Squat"),
        )

        assert [step.name for step in steps] == ["Squat", "Bicycle Crunch"]

    def test_a_step_without_a_matching_title_or_codes_has_no_name(self, tmp_path):
        steps = self._steps(
            tmp_path,
            self._step(0, *self._codes(28, 61)),
            self._step(1),
            self._title(0, 6, 0, "Bicycle Crunch"),
        )

        assert [step.name for step in steps] == [None, None]

    def test_category_zero_and_name_zero_still_match(self, tmp_path):
        steps = self._steps(tmp_path, self._step(0, *self._codes(0, 0)), self._title(0, 0, 0, "Bench"))

        assert [step.name for step in steps] == ["Bench"]

    def test_the_first_title_of_a_repeated_pair_wins(self, tmp_path):
        steps = self._steps(
            tmp_path,
            self._step(0, *self._codes(1, 2)),
            self._title(0, 1, 2, "First"),
            self._title(1, 1, 2, "Second"),
        )

        assert [step.name for step in steps] == ["First"]

    def test_a_step_keeps_its_own_name_over_the_title(self, tmp_path):
        steps = self._steps(
            tmp_path,
            self._step(0, (0, _STRING, "Heavy day with Bob"), *self._codes(1, 2)),
            self._title(0, 1, 2, "Bench Press"),
        )

        assert [step.name for step in steps] == ["Heavy day with Bob"]

    def test_the_name_is_trimmed_and_an_empty_one_is_none(self, tmp_path):
        steps = self._steps(
            tmp_path,
            self._step(0, *self._codes(1, 2)),
            self._step(1, *self._codes(3, 4)),
            self._title(0, 1, 2, "  Press  "),
            self._title(1, 3, 4, "   "),
        )

        assert [step.name for step in steps] == ["Press", None]

    def test_a_long_name_is_cut_to_250_characters(self, tmp_path):
        # A FIT string field holds at most 255 bytes, so 254 characters is the longest a file can send.
        steps = self._steps(
            tmp_path,
            self._step(0, (0, _STRING, "y" * 254), *self._codes(1, 2)),
        )

        assert [step.name for step in steps] == ["y" * 250]

    def test_a_long_title_name_is_cut_not_refused(self, tmp_path):
        steps = self._steps(
            tmp_path,
            self._step(0, *self._codes(1, 2)),
            self._title(0, 1, 2, "t" * 254),
        )

        assert [step.name for step in steps] == ["t" * 250]


def _float_developer_power_file(power: float) -> bytes:
    """A record whose developer field, a float32 mapped to native record power, holds ``power``."""
    uint8, uint16, float32 = 0x02, 0x84, 0x88
    description = fit_files.raw_message(
        206,
        [(0, uint8, 0), (1, uint8, 1), (2, uint8, float32), (14, uint16, 20), (15, uint8, 7)],
        local_type=5,
    )
    record = fit_files.raw_message(
        _RECORD,
        [(253, _UINT32, int((_T0 - fit_files._FIT_EPOCH).total_seconds()))],
        local_type=6,
        developer_fields=[(1, 0, struct.pack("<f", power))],
    )
    developer_id = fit_files.raw_message(207, [(3, uint8, 0)], local_type=4)
    return fit_files.fit_file(developer_id, description, record, _session_message())


class TestUnusableFiles:
    def test_a_non_finite_developer_value_is_a_missing_value(self, tmp_path):
        (session,) = _decode(tmp_path, _float_developer_power_file(math.inf)).sessions

        assert session.samples.power == (None,)

    def test_a_finite_developer_value_is_kept(self, tmp_path):
        (session,) = _decode(tmp_path, _float_developer_power_file(250.0)).sessions

        assert session.samples.power == (250,)

    def test_a_file_whose_header_overstates_the_structure_is_refused(self, tmp_path):
        content = bytearray(fit_files.fit_file(fit_files.message("workout", wkt_name="x"), _session_message()))
        content[4:8] = struct.pack("<I", struct.unpack("<I", content[4:8])[0] - 3)
        content[12:14] = struct.pack("<H", fit_files._crc(bytes(content[:12])))

        with pytest.raises(core_exceptions.InvalidInputError, match="Can't parse FIT file"):
            _decode(tmp_path, bytes(content))

    def test_a_file_with_neither_sessions_nor_records_is_refused(self, tmp_path):
        content = fit_files.fit_file(fit_files.message("file_id", type=4, manufacturer=1))

        with pytest.raises(core_exceptions.InvalidInputError, match="no session"):
            _decode(tmp_path, content)

    def test_two_sessions_starting_together_are_refused(self, tmp_path):
        content = fit_files.fit_file(_session_message(), _session_message())

        with pytest.raises(core_exceptions.InvalidInputError, match="start at the same time"):
            _decode(tmp_path, content)

    def test_a_file_past_the_lap_limit_is_refused(self, tmp_path, monkeypatch):
        monkeypatch.setattr(recording, "MAX_LAPS_PER_FILE", 1)
        lap = fit_files.message("lap", 4, start_time=_T0, timestamp=_T0)
        content = fit_files.fit_file(lap, lap, _session_message())

        with pytest.raises(core_exceptions.InvalidInputError, match="more than 1 laps"):
            _decode(tmp_path, content)

    def test_a_file_past_the_field_description_limit_is_refused(self, tmp_path, monkeypatch):
        monkeypatch.setattr(recording, "MAX_FIELD_DESCRIPTIONS_PER_FILE", 1)
        uint16 = 0x84
        descriptions = [
            fit_files.raw_message(
                206, [(0, _UINT8, 0), (1, _UINT8, number), (14, uint16, 20), (15, _UINT8, 7)], local_type=5
            )
            for number in (1, 2)
        ]
        developer_id = fit_files.raw_message(207, [(3, _UINT8, 0)], local_type=4)
        content = fit_files.fit_file(developer_id, *descriptions, _session_message())

        with pytest.raises(core_exceptions.InvalidInputError, match="more than 1 field descriptions"):
            _decode(tmp_path, content)
