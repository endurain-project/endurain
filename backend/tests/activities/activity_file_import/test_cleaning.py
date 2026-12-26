"""Tests that cleaning merges duplicate times, drops null island, heart rate zeros and speeds above the sport's cap."""

from datetime import UTC, datetime, timedelta

import pytest

import core.exceptions as core_exceptions
import modules.activities.activity_file_import.cleaning as cleaning
import modules.activities.activity_file_import.recording as recording
from tests.activities.activity_file_import import assembled
from tests.activities.activity_file_import.assembled import assemble_recording, make_recording, session

_T0 = datetime(2026, 6, 20, 8, 0, 0, tzinfo=UTC)

#: Degrees of latitude that are 155 metres.
_METRES_155 = 155 / 111_195


def _at(second: float) -> datetime:
    return _T0 + timedelta(seconds=second)


def _clean(rows, sport: str | None = "running") -> recording.Samples:
    return cleaning.clean_session(session(rows, sport=sport)).samples


def _track(sport: str | None, *lats: float) -> recording.Samples:
    return _clean([{"time": _at(index), "lat": lat, "lon": 10.0} for index, lat in enumerate(lats)], sport)


def test_duplicate_times_become_one_row_with_the_first_known_value_of_each_channel():
    samples = _clean(
        [
            {"time": _at(0), "heart_rate": 120},
            {"time": _at(1), "heart_rate": None, "power": 200, "cadence": 80.0},
            {"time": _at(1), "heart_rate": 130, "power": 250, "temperature": 20.0},
            {"time": _at(1), "heart_rate": 140, "cadence": 90.0},
            {"time": _at(2), "heart_rate": 150},
        ]
    )

    assert samples.time == (_at(0), _at(1), _at(2))
    assert samples.heart_rate == (120, 130, 150)
    assert samples.power == (None, 200, None)
    assert samples.cadence == (None, 80.0, None)
    assert samples.temperature == (None, 20.0, None)


def test_merging_the_duplicate_times_of_a_large_file_takes_time_linear_in_its_rows():
    import time

    rows = [{"time": _at(index // 2), "heart_rate": 100 + index % 50} for index in range(80_000)]
    recorded = session(rows)

    started = time.perf_counter()
    samples = cleaning.clean_session(recorded).samples
    elapsed = time.perf_counter() - started

    assert len(samples) == 40_000
    assert elapsed < 3.0


def test_duplicate_times_take_the_position_as_a_pair_from_one_row():
    samples = _clean(
        [
            {"time": _at(1), "lat": 41.0, "lon": None},
            {"time": _at(1), "lat": 42.0, "lon": 11.0},
        ]
    )

    assert (samples.lat, samples.lon) == ((42.0,), (11.0,))


def test_a_position_at_null_island_is_cleared_and_the_other_channels_stay():
    samples = _clean(
        [
            {"time": _at(0), "lat": 41.0, "lon": 10.0},
            {"time": _at(1), "lat": 0.0, "lon": 0.0, "heart_rate": 140, "altitude": 12.0},
        ]
    )

    assert samples.lat == (41.0, None)
    assert samples.lon == (10.0, None)
    assert samples.heart_rate == (None, 140)
    assert samples.altitude == (None, 12.0)


def test_a_heart_rate_of_zero_is_a_dropout_but_zero_cadence_and_power_are_kept():
    samples = _clean(
        [
            {"time": _at(0), "heart_rate": 0, "cadence": 0.0, "power": 0},
            {"time": _at(1), "heart_rate": 90, "cadence": 80.0, "power": 150},
        ]
    )

    assert samples.heart_rate == (None, 90)
    assert samples.cadence == (0.0, 80.0)
    assert samples.power == (0, 150)


@pytest.mark.parametrize(
    ("sport", "speed", "expected"),
    [
        ("running", 13.0, None),
        ("running", 12.0, 12.0),
        ("walking", 13.0, None),
        ("hiking", 13.0, None),
        ("cycling", 13.0, 13.0),
        ("cycling", 35.0, 35.0),
        ("cycling", 36.0, None),
        ("virtualride", 36.0, None),
        ("swimming", 7.0, None),
        ("swimming", 6.0, 6.0),
        ("rowing", 10.0, 10.0),
        ("rowing", 11.0, None),
        ("kayaking", 11.0, None),
        ("stand_up_paddleboarding", 11.0, None),
        ("sailing", 49.0, 49.0),
        ("sailing", 51.0, None),
        ("windsurf", 49.0, 49.0),
        ("windsurf", 51.0, None),
        ("surf", 49.0, 49.0),
        ("surf", 51.0, None),
        ("yoga", 49.0, 49.0),
        ("yoga", 51.0, None),
        ("not a sport", 51.0, None),
        (None, 49.0, 49.0),
        (None, 51.0, None),
    ],
)
def test_a_device_speed_above_the_sports_cap_is_cleared(sport, speed, expected):
    samples = _clean([{"time": _at(0), "speed": 2.0}, {"time": _at(1), "speed": speed}], sport)

    assert samples.speed == (2.0, expected)


def test_a_device_distance_is_never_changed():
    samples = _clean([{"time": _at(0), "distance": 0.0, "speed": 99.0}, {"time": _at(1), "distance": 5000.0}])

    assert samples.distance == (0.0, 5000.0)


def test_a_one_sample_gps_jump_is_dropped_and_the_track_continues_from_the_last_kept_point():
    samples = _track("running", 41.0, 41.0 + _METRES_155, 41.00002, 41.00004)

    assert samples.lat == (41.0, None, 41.00002, 41.00004)
    assert samples.lon == (10.0, None, 10.0, 10.0)


def test_a_stale_first_fix_is_dropped_and_the_track_after_it_kept():
    # A watch's first fix can be where it last saw the sky; the track that follows agrees with itself.
    stale, start = 41.0, 41.0 + _METRES_155
    samples = _track("running", stale, start, start + 3 / 111_195, start + 6 / 111_195)

    assert samples.lat == (None, start, start + 3 / 111_195, start + 6 / 111_195)


def test_a_jump_right_after_the_first_fix_is_dropped_and_the_first_fix_kept():
    samples = _track("running", 41.0, 41.0 + _METRES_155, 41.0 + 3 / 111_195)

    assert samples.lat == (41.0, None, 41.0 + 3 / 111_195)


def test_a_glitch_right_after_a_valid_first_fix_is_dropped_and_the_first_fix_kept_when_the_track_agrees_with_it():
    glitch = 41.0 + 1000 / 111_195
    track = 41.0 + 3 / 111_195
    samples = _track("running", 41.0, glitch, track, track, track, track)

    assert samples.lat == (41.0, None, track, track, track, track)


def test_two_consecutive_bad_points_are_both_dropped():
    samples = _track("running", 41.0, 41.0 + _METRES_155, 41.0 + 2 * _METRES_155, 41.00003)

    assert samples.lat == (41.0, None, None, 41.00003)


def _fixes(start_second: int, count: int, lat: float) -> list[dict]:
    """One fix per second, walking north at about 3 m/s from ``lat``."""
    return [
        {"time": _at(start_second + i), "lat": lat + i * 3 / 111_195, "lon": 10.0, "heart_rate": 140}
        for i in range(count)
    ]


def test_two_stale_first_fixes_far_away_are_dropped_and_the_real_track_kept():
    stale = _fixes(0, 2, 41.0 + 5000 / 111_195)
    real = _fixes(2, 30, 41.0)

    samples = _clean(stale + real)

    assert samples.lat[:2] == (None, None)
    assert all(value is not None for value in samples.lat[2:])


def test_judging_a_long_run_of_glitches_before_the_track_takes_time_linear_in_its_fixes():
    import time

    glitches = [{"time": _at(index), "lat": 10.0 if index % 2 else -10.0, "lon": 10.0} for index in range(40_000)]
    track = _fixes(40_000, 3, 41.0)
    recorded = session(glitches + track)

    started = time.perf_counter()
    lat = cleaning.clean_session(recorded).samples.lat
    elapsed = time.perf_counter() - started

    assert lat[:40_000] == (None,) * 40_000
    assert lat[40_000:] == tuple(row["lat"] for row in track)
    assert elapsed < 3.0


def test_a_multi_fix_glitch_the_track_returns_from_is_dropped():
    before = _fixes(0, 20, 41.0)
    glitch = _fixes(20, 5, 41.0 + 2000 / 111_195)
    after = _fixes(25, 20, 41.0 + 20 * 3 / 111_195)

    samples = _clean(before + glitch + after)

    assert samples.lat[20:25] == (None,) * 5
    assert all(value is not None for value in samples.lat[:20] + samples.lat[25:])


def test_a_long_stretch_between_two_small_gps_corrections_is_kept():
    # A fix that snaps 20 m on reacquisition breaks the run twice; minutes later every fix is "reachable" again.
    step, jump = 3 / 111_195, 20 / 111_195
    first = _fixes(0, 100, 41.0)
    second = _fixes(100, 300, 41.0 + 100 * step + jump)
    third = _fixes(400, 100, 41.0 + 400 * step + 2 * jump)

    samples = _clean(first + second + third)

    assert all(value is not None for value in samples.lat)


def test_a_transfer_during_a_pause_is_kept_as_the_track_after_it():
    # 10 km in the five minutes the timer was stopped is 33 m/s, faster than a run, but both sides are real.
    before = _fixes(0, 30, 41.0)
    after = _fixes(330, 30, 41.0 + 10_000 / 111_195)

    samples = _clean(before + after)

    assert all(value is not None for value in samples.lat)


def test_a_step_under_a_second_is_judged_over_a_second():
    # A runner's cap is 12 m/s: 5 m in half a second is kept, and so is the 10 m after it, as a second's worth of
    # time; the 15 m after that, 17 m/s over a second, is not.
    metre = 1 / 111_195
    rows = [
        {"time": _at(0), "lat": 41.0, "lon": 10.0},
        {"time": _at(0.5), "lat": 41.0 + 5 * metre, "lon": 10.0},
        {"time": _at(0.75), "lat": 41.0 + 15 * metre, "lon": 10.0},
        {"time": _at(1), "lat": 41.0 + 32 * metre, "lon": 10.0},
    ]

    samples = _clean(rows)

    assert samples.lat == (41.0, 41.0 + 5 * metre, 41.0 + 15 * metre, None)


def test_a_gap_in_the_track_is_compared_with_the_last_kept_point_over_the_time_since_it():
    # 155 m over 60 s is 2.6 m/s although the sample in between carries no position.
    rows = [
        {"time": _at(0), "lat": 41.0, "lon": 10.0},
        {"time": _at(30), "heart_rate": 130},
        {"time": _at(60), "lat": 41.0 + _METRES_155, "lon": 10.0},
    ]

    assert _clean(rows).lat == (41.0, None, 41.0 + _METRES_155)


@pytest.mark.parametrize(
    ("sport", "metres_per_second"),
    [("windsurf", 25.0), ("kitesurf", 25.0), ("sailing", 20.0), ("surf", 12.0), ("rowing", 7.0), ("kayaking", 7.0)],
)
def test_a_water_track_at_the_speed_its_craft_reaches_keeps_every_position(sport, metres_per_second):
    step = metres_per_second / 111_195
    lats = [41.0 + index * step for index in range(60)]

    assert _track(sport, *lats).lat == tuple(lats)


def test_a_step_below_the_bike_cap_is_kept_on_a_ride_and_dropped_on_a_run():
    thirty_metres = 30 / 111_195

    assert _track("cycling", 41.0, 41.0 + thirty_metres).lat == (41.0, 41.0 + thirty_metres)
    assert _track("running", 41.0, 41.0 + thirty_metres).lat == (41.0, None)


def test_a_session_keeps_everything_but_its_samples():
    original = session([{"time": _at(0), "heart_rate": 0}], sport="cycling")

    cleaned = cleaning.clean_session(original)

    assert cleaned.sport == "cycling"
    assert cleaned.start_time == original.start_time
    assert cleaned.samples.heart_rate == (None,)


def test_assembly_cleans_a_session_before_it_builds_its_streams():
    rows = [{"time": _at(second), "heart_rate": 0 if second == 1 else 140} for second in range(3)]

    (payload,) = assemble_recording(make_recording(session(rows)))

    assert assembled.values(payload, "heart_rate") == [140, 140]


def test_a_channel_value_outside_what_the_file_formats_hold_is_dropped():
    samples = _clean(
        [
            {"time": _at(0), "heart_rate": 256, "cadence": 255.0, "power": 3_001, "temperature": 101.0},
            {"time": _at(1), "heart_rate": 10**300, "cadence": -1.0, "power": 10**300, "temperature": -101.0},
            {"time": _at(2), "cadence": float("inf"), "temperature": float("nan")},
        ]
    )

    assert samples.heart_rate == (None, None, None)
    assert samples.cadence == (None, None, None)
    assert samples.power == (None, None, None)
    assert samples.temperature == (None, None, None)


def test_a_channel_value_at_the_edge_of_its_range_is_kept():
    samples = _clean(
        [
            {"time": _at(0), "heart_rate": 255, "cadence": 254.0, "power": 3_000, "temperature": 100.0},
            {"time": _at(1), "heart_rate": 1, "cadence": 0.0, "power": 0, "temperature": -100.0},
        ]
    )

    assert samples.heart_rate == (255, 1)
    assert samples.cadence == (254.0, 0.0)
    assert samples.power == (3_000, 0)
    assert samples.temperature == (100.0, -100.0)


def test_a_distance_altitude_or_speed_outside_what_a_session_can_hold_is_dropped():
    month = 24 * 24 * 3600
    samples = _clean(
        [
            {"time": _at(0), "distance": -1.0, "altitude": -10_000.0, "speed": -0.1},
            {"time": _at(1), "distance": month * 50.0 + 1, "altitude": 10_000.0, "speed": float("nan")},
            {"time": _at(2), "distance": float("inf"), "altitude": float("-inf")},
            {"time": _at(3), "distance": month * 50.0, "altitude": 9_999.99, "speed": 0.0},
            {"time": _at(4), "distance": 0.0, "altitude": -9_999.99},
        ]
    )

    assert samples.distance == (None, None, None, month * 50.0, 0.0)
    assert samples.altitude == (None, None, None, 9_999.99, -9_999.99)
    assert samples.speed == (None, None, None, 0.0, None)


def test_a_session_whose_samples_span_longer_than_their_offsets_can_hold_is_refused():
    longest = 24 * 24 * 3600

    assert len(_clean([{"time": _at(0)}, {"time": _at(longest)}])) == 2
    with pytest.raises(core_exceptions.InvalidInputError, match="longer than 24 days"):
        _clean([{"time": _at(0)}, {"time": _at(longest + 1)}])


def test_the_longest_session_fits_the_millisecond_offsets_of_its_samples():
    assert recording.MAX_SESSION_SECONDS * 1000 <= 2**31 - 1


def test_a_dropout_or_corrupt_reading_does_not_hide_the_real_one_it_shares_a_time_with():
    samples = _clean(
        [
            {"time": _at(0), "heart_rate": 0, "cadence": -1.0, "temperature": 500.0},
            {"time": _at(0), "heart_rate": 150, "cadence": 80.0, "temperature": 20.0},
            {"time": _at(1), "heart_rate": 300, "power": 70_000},
            {"time": _at(1), "heart_rate": 140, "power": 200},
        ]
    )

    assert samples.heart_rate == (150, 140)
    assert samples.cadence == (80.0, None)
    assert samples.temperature == (20.0, None)
    assert samples.power == (None, 200)


def _fast_fixes(count: int, rate_hz: int, jitter: float = 1 / 111_195, glitch_at: int | None = None) -> list[dict]:
    """Fixes at ``rate_hz`` standing still but for ``jitter`` degrees of latitude every other fix, and a 1 km glitch."""
    return [
        {
            "time": _at(index / rate_hz),
            "lat": 41.0 + (index % 2) * jitter + (1000 / 111_195 if index == glitch_at else 0),
            "lon": 10.0,
        }
        for index in range(count)
    ]


def test_gps_jitter_between_fixes_less_than_a_second_apart_is_not_a_speed():
    # 1 m of jitter in 0.05 s is 20 m/s, over a runner's cap, but it is noise, not a step.
    samples = _clean(_fast_fixes(100, 20))

    assert all(value is not None for value in samples.lat)


@pytest.mark.parametrize("rate_hz", [20, 1])
def test_a_one_sample_glitch_is_dropped_at_any_rate(rate_hz):
    samples = _clean(_fast_fixes(100, rate_hz, glitch_at=50))

    assert samples.lat[50] is None
    assert sum(value is None for value in samples.lat) == 1
