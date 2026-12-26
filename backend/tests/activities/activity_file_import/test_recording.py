"""Tests that the recording contract keeps samples in time order, cuts sessions half-open and enforces file limits."""

from datetime import UTC, datetime, timedelta

import pytest

import core.exceptions as core_exceptions
import modules.activities.activity_file_import.recording as recording

_T0 = datetime(2026, 6, 20, 8, 0, 0, tzinfo=UTC)


def _at(second: float) -> datetime:
    return _T0 + timedelta(seconds=second)


def _builder() -> recording.SamplesBuilder:
    return recording.SamplesBuilder(recording.FileLimits())


def test_rows_appended_in_order_keep_their_order_and_every_channel():
    builder = _builder()
    builder.append(_at(0), lat=1.0, lon=2.0, heart_rate=120)
    builder.append(_at(1), power=200, temperature=21.5)

    samples = builder.build()

    assert len(samples) == len(builder) == 2
    assert samples.time == (_at(0), _at(1))
    assert samples.lat == (1.0, None)
    assert samples.heart_rate == (120, None)
    assert samples.power == (None, 200)
    assert samples.temperature == (None, 21.5)


def test_rows_appended_out_of_order_are_sorted_keeping_the_order_of_equal_times():
    builder = _builder()
    builder.append(_at(2), heart_rate=3)
    builder.append(_at(0), heart_rate=1)
    builder.append(_at(1), heart_rate=2)
    builder.append(_at(1), heart_rate=22)

    samples = builder.build()

    assert samples.time == (_at(0), _at(1), _at(1), _at(2))
    assert samples.heart_rate == (1, 2, 22, 3)


def test_samples_between_is_half_open():
    builder = _builder()
    for second in range(5):
        builder.append(_at(second), heart_rate=second)
    samples = builder.build()

    first = recording.samples_between(samples, _at(0), _at(2))
    second = recording.samples_between(samples, _at(2), None)

    assert first.heart_rate == (0, 1)
    assert second.heart_rate == (2, 3, 4)
    assert len(recording.samples_between(samples, _at(10), None)) == 0


def test_the_sample_limit_refuses_the_file_past_it(monkeypatch):
    monkeypatch.setattr(recording, "MAX_SAMPLES_PER_FILE", 2)
    builder = _builder()
    builder.append(_at(0))
    builder.append(_at(1))

    with pytest.raises(core_exceptions.InvalidInputError, match="more than 2 samples"):
        builder.append(_at(2))


def test_the_session_limit_refuses_the_file_past_it(monkeypatch):
    monkeypatch.setattr(recording, "MAX_SESSIONS_PER_FILE", 1)
    limits = recording.FileLimits()
    limits.count_session()

    with pytest.raises(core_exceptions.InvalidInputError, match="more than 1 sessions"):
        limits.count_session()


def test_split_at_pauses_starts_a_run_at_the_first_time_at_or_after_each_resume():
    times = [_at(second) for second in (0, 1, 5, 6, 7, 20)]
    pauses = [
        recording.Pause(start=_at(1.5), end=_at(5)),
        recording.Pause(start=_at(7.2), end=_at(10)),
        recording.Pause(start=_at(11), end=_at(15)),
    ]

    assert recording.split_at_pauses(times, pauses) == [range(0, 2), range(2, 5), range(5, 6)]


def test_split_at_pauses_ignores_a_pause_outside_the_times():
    times = [_at(second) for second in (10, 11, 12)]
    pauses = [recording.Pause(start=_at(0), end=_at(5)), recording.Pause(start=_at(20), end=_at(30))]

    assert recording.split_at_pauses(times, pauses) == [range(0, 3)]
    assert recording.split_at_pauses([], pauses) == []


@pytest.mark.parametrize(
    ("limit", "count", "label"),
    [
        ("MAX_LAPS_PER_FILE", "count_lap", "laps"),
        ("MAX_LENGTHS_PER_FILE", "count_length", "lengths"),
        ("MAX_SETS_PER_FILE", "count_set", "sets"),
        ("MAX_CLIMBS_PER_FILE", "count_climb", "climbs"),
        ("MAX_WORKOUT_STEPS_PER_FILE", "count_workout_step", "workout steps"),
        ("MAX_TIMER_EVENTS_PER_FILE", "count_timer_event", "timer events"),
        ("MAX_EXERCISE_TITLES_PER_FILE", "count_exercise_title", "exercise titles"),
        ("MAX_SPLIT_SUMMARIES_PER_FILE", "count_split_summary", "split summaries"),
        ("MAX_FIELD_DESCRIPTIONS_PER_FILE", "count_field_description", "field descriptions"),
    ],
)
def test_each_count_limit_refuses_the_file_past_it(monkeypatch, limit, count, label):
    monkeypatch.setattr(recording, limit, 1)
    limits = recording.FileLimits()
    getattr(limits, count)()

    with pytest.raises(core_exceptions.InvalidInputError, match=f"more than 1 {label}"):
        getattr(limits, count)()


def test_nesting_past_the_depth_limit_is_refused(monkeypatch):
    monkeypatch.setattr(recording, "MAX_XML_DEPTH", 3)
    limits = recording.FileLimits()
    limits.check_depth(3)

    with pytest.raises(core_exceptions.InvalidInputError, match="more than 3 levels deep"):
        limits.check_depth(4)


_LONGEST = 24 * 24 * 3600


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1, _LONGEST + 1, 1e300, True, "60", (60,)])
def test_a_time_that_is_not_a_plausible_number_is_none(value):
    summary = recording.DeviceSummary(total_elapsed_time=value, total_timer_time=value)
    lap = recording.Lap(start_time=_T0, total_elapsed_time=value, total_timer_time=value)
    length = recording.Length(total_elapsed_time=value, total_timer_time=value)
    split = recording.SplitSummary(total_timer_time=value)

    assert (summary.total_elapsed_time, summary.total_timer_time) == (None, None)
    assert (lap.total_elapsed_time, lap.total_timer_time) == (None, None)
    assert (length.total_elapsed_time, length.total_timer_time) == (None, None)
    assert split.total_timer_time is None


@pytest.mark.parametrize(
    ("field", "kept", "dropped"),
    [
        ("total_elapsed_time", (0, _LONGEST), (-0.1, _LONGEST + 1)),
        ("distance", (0.0, _LONGEST * 50.0), (-1.0, _LONGEST * 50.0 + 1)),
        ("calories", (0, 2**31 - 1), (-1, 2**31)),
        ("avg_heart_rate", (1, 255), (0, 256)),
        ("max_cadence", (0, 254), (-1, 255)),
        ("avg_fractional_cadence", (0.0, 1.0), (-0.1, 1.1)),
        ("normalized_power", (0, 3_000), (-1, 3_001)),
        ("max_power", (0, 3_000), (-1, 3_001)),
        ("max_speed", (0.0, 50.0), (-0.1, 50.1)),
        ("total_ascent", (0, _LONGEST * 50), (-1, _LONGEST * 50 + 1)),
        ("total_cycles", (0, 2**31 - 1), (-1, 2**31)),
        ("workout_rpe", (10, 100), (-1, 101)),
        ("start_lat", (-90.0, 90.0), (-90.1, 90.1)),
        ("start_lon", (-180.0, 180.0), (-180.1, 180.1)),
    ],
)
def test_a_device_summary_keeps_a_value_within_its_range_and_drops_one_outside(field, kept, dropped):
    for value in kept:
        assert getattr(recording.DeviceSummary(**{field: value}), field) == value
    for value in dropped:
        assert getattr(recording.DeviceSummary(**{field: value}), field) is None


def test_a_lap_and_a_length_drop_only_their_implausible_values():
    lap = recording.Lap(
        start_time=_T0,
        total_distance=1e300,
        total_calories=-5,
        avg_heart_rate=10**300,
        total_work=2**31,
        min_altitude=-10_000.0,
        max_altitude=1_200.0,
        avg_step_length=float("inf"),
        sport="running",
    )
    length = recording.Length(message_index=3, total_strokes=2**40, avg_speed=float("nan"), avg_swimming_cadence=30)

    assert (lap.total_distance, lap.total_calories, lap.avg_heart_rate, lap.total_work) == (None, None, None, None)
    assert (lap.min_altitude, lap.max_altitude, lap.avg_step_length, lap.sport) == (None, 1_200.0, None, "running")
    assert (length.message_index, length.total_strokes, length.avg_speed, length.avg_swimming_cadence) == (
        3,
        None,
        None,
        30,
    )
