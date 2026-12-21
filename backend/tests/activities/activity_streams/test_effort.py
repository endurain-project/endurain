"""Training-effort maths."""

import dataclasses
import math

import pytest

import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.effort as effort
import modules.activities.activity_streams.zones as activity_streams_zones


def _samples(seconds: list[float], **channels) -> activity_streams_contracts.ParsedSamples:
    return activity_streams_contracts.ParsedSamples(offsets_ms=[round(s * 1000) for s in seconds], **channels)


def _wave(count: int, middle: float, height: float, period: float) -> list[float]:
    """Return a whole-number sine wave sampled every second."""
    return [float(round(middle + height * math.sin(2 * math.pi * i / period))) for i in range(count)]


def _run(count: int, speed: float, slope: float | None) -> activity_streams_contracts.ParsedSamples:
    """Return ``count`` one-second samples at a constant speed, up a constant slope when one is given."""
    seconds = list(range(count))
    distance = [speed * s for s in seconds]
    elevation = None if slope is None else [slope * d for d in distance]
    return _samples(seconds, speed=[speed] * count, distance=distance, elevation=elevation)


class TestMinettiRatio:
    @pytest.mark.parametrize(
        ("grade", "expected"),
        [(0.0, 1.0), (0.1, 1.6578), (-0.1, 0.5977), (-0.2, 0.5000), (-0.4, 1.0027)],
    )
    def test_reference_values(self, grade, expected):
        assert effort.minetti_ratio(grade) == pytest.approx(expected, abs=1e-4)

    @pytest.mark.parametrize("limit", [0.45, -0.45])
    def test_a_grade_beyond_the_model_counts_as_its_limit(self, limit):
        assert effort.minetti_ratio(limit * 2) == effort.minetti_ratio(limit)


class TestHeartRateHistogram:
    def test_it_counts_the_seconds_held_at_each_rounded_bpm_from_the_lowest(self):
        samples = _samples([0, 1, 2, 3, 4], heart_rate=[100, 100.4, 102, 102, 102])

        assert effort.heart_rate_histogram(samples) == (100, [2.0, 0.0, 2.0])

    def test_it_matches_the_time_the_zones_hold(self):
        heart_rate = [100, 130, 150, 170, 190, 190, 130]
        samples = _samples(list(range(7)), heart_rate=heart_rate)
        zones = activity_streams_zones.compute_zone_breakdown_sync(
            samples.offsets_ms, heart_rate, [120, 140, 160, 180], zero_counts=False
        )

        histogram = effort.heart_rate_histogram(samples)

        assert histogram is not None
        low, seconds = histogram
        assert zones is not None
        assert sum(seconds) == pytest.approx(sum(zones.time_seconds))
        assert seconds[130 - low] == 1.0
        assert seconds[190 - low] == 2.0

    def test_a_dropout_keeps_its_own_time_and_the_sample_before_it_gains_none(self):
        samples = _samples([0, 1, 2, 3], heart_rate=[120, 0, None, 120])

        assert effort.heart_rate_histogram(samples) == (120, [1.0])

    def test_there_is_none_without_heart_rate(self):
        assert effort.heart_rate_histogram(_samples([0, 1, 2])) is None

    def test_there_is_none_when_the_samples_hold_no_time(self):
        assert effort.heart_rate_histogram(_samples([5, 5], heart_rate=[120, 121])) is None

    def test_a_pause_adds_no_more_than_the_threshold(self):
        samples = _samples([0, 1, 2, 3, 1000], heart_rate=[150] * 5)

        histogram = effort.heart_rate_histogram(samples)

        assert histogram == (150, [3.0 + 15.0])


def _normalized(speeds: list[float]) -> float:
    """Return the normalized speed of one-second speeds: the 30-second rolling mean's 4th-power mean, 4th root."""
    rolling = [sum(speeds[i - 29 : i + 1]) / 30 for i in range(29, len(speeds))]
    return (sum(value**4 for value in rolling) / len(rolling)) ** 0.25


class TestNormalizedGradedSpeed:
    def test_a_steady_flat_run_is_its_plain_moving_speed_over_its_moving_time(self):
        assert effort.normalized_graded_speed(_run(60, 3.0, 0.0)) == (pytest.approx(3.0), pytest.approx(59.0))

    def test_without_elevation_the_grade_is_zero(self):
        assert effort.normalized_graded_speed(_run(60, 3.0, None)) == (pytest.approx(3.0), pytest.approx(59.0))

    def test_a_constant_ten_percent_climb_scales_the_speed_by_the_climbing_cost(self):
        speed, _ = effort.normalized_graded_speed(_run(120, 3.0, 0.1))

        assert speed == pytest.approx(3.0 * 1.6578, rel=1e-3)

    def test_a_constant_descent_counts_for_less(self):
        speed, _ = effort.normalized_graded_speed(_run(120, 3.0, -0.1))

        assert speed == pytest.approx(3.0 * 0.5977, rel=1e-3)

    def test_repeats_count_for_more_than_their_average_speed(self):
        speeds = ([5.0] * 60 + [2.0] * 60) * 5
        samples = _samples(list(range(600)), speed=speeds)

        speed, seconds = effort.normalized_graded_speed(samples)

        # The last sample holds no time, so the last one-second speed is not counted.
        assert speed == pytest.approx(_normalized(speeds[:-1]))
        assert speed > 3.5
        assert seconds == pytest.approx(599.0)

    def test_stopped_samples_count_neither_their_speed_nor_their_time(self):
        speeds = [4.0] * 120 + [0.1] * 60
        samples = _samples(list(range(180)), speed=speeds)

        assert effort.normalized_graded_speed(samples) == (pytest.approx(4.0), pytest.approx(119.0))

    def test_a_pause_adds_no_more_than_the_threshold(self):
        seconds = [*range(60), *range(1000, 1060)]
        samples = _samples(seconds, speed=[2.0] * 60 + [6.0] * 60)

        speed, held = effort.normalized_graded_speed(samples)

        # The 941 s gap after the 60th sample holds 15 s of 2 m/s, and the last sample holds nothing.
        assert held == pytest.approx(59 + 15 + 59)
        assert speed == pytest.approx(_normalized([2.0] * 74 + [6.0] * 59))

    def test_a_sample_every_five_seconds_counts_for_the_five_seconds_it_holds(self):
        speeds = [4.0] * 300 + [2.0] * 300
        every_second = effort.normalized_graded_speed(_samples(list(range(600)), speed=speeds))
        every_five = effort.normalized_graded_speed(_samples(list(range(0, 600, 5)), speed=speeds[::5]))

        assert every_five[0] == pytest.approx(_normalized([4.0] * 300 + [2.0] * 295))
        assert every_five[0] == pytest.approx(every_second[0], rel=1e-2)
        assert every_five[1] == pytest.approx(595.0)

    def test_there_is_none_with_less_moving_time_than_the_rolling_window(self):
        assert effort.normalized_graded_speed(_run(30, 3.0, 0.0)) is None

    def test_there_is_none_when_nothing_moves(self):
        assert effort.normalized_graded_speed(_samples([0, 1, 2], speed=[0.0, 0.2, None])) is None

    def test_there_is_none_without_a_speed_channel(self):
        assert effort.normalized_graded_speed(_samples([0, 1, 2], heart_rate=[100, 100, 100])) is None

    def test_samples_without_a_distance_are_flat(self):
        seconds = list(range(60))
        distance: list[float | None] = [None] * 60
        samples = _samples(seconds, speed=[3.0] * 60, distance=distance, elevation=[float(s) for s in seconds])

        assert effort.normalized_graded_speed(samples) == (pytest.approx(3.0), pytest.approx(59.0))


class TestEffortOf:
    def test_it_combines_both_values(self):
        samples = _samples(
            list(range(60)), speed=[3.0] * 60, heart_rate=[150] * 60, distance=[3.0 * s for s in range(60)]
        )

        result = effort.effort_of(samples, on_foot=True)

        assert result is not None
        assert result.hr_min_bpm == 150
        assert result.hr_seconds == (59.0,)
        assert (result.normalized_graded_speed, result.moving_seconds) == (pytest.approx(3.0), pytest.approx(59.0))
        assert not result.hr_rejected

    def test_heart_rate_alone_has_no_speed(self):
        result = effort.effort_of(_samples([0, 1, 2], heart_rate=[100, 100, 100]), on_foot=True)

        assert result is not None
        assert (result.normalized_graded_speed, result.moving_seconds) == (None, None)
        assert result.hr_seconds == (2.0,)

    def test_speed_alone_has_no_histogram(self):
        result = effort.effort_of(_samples([0, 1, 2], speed=[3.0, 3.0, 3.0]), on_foot=True)

        assert result is not None
        assert (result.hr_min_bpm, result.hr_seconds) == (None, None)

    def test_the_effort_is_empty_when_the_samples_hold_neither(self):
        result = effort.effort_of(_samples([0, 1, 2], power=[100, 100, 100]), on_foot=True)

        assert (result.hr_min_bpm, result.hr_seconds, result.normalized_graded_speed) == (None, None, None)

    def test_a_faulty_reading_is_left_out_of_the_histogram(self):
        heart_rate = [150.0] * 100
        heart_rate[50:55] = [220.0] * 5

        result = effort.effort_of(_samples(list(range(100)), heart_rate=heart_rate), on_foot=True)

        assert (result.hr_min_bpm, result.hr_seconds) == (150, (99.0,))

    @pytest.mark.parametrize(
        ("on_foot", "expected"),
        [
            # The 150 s of the high start and the 5 s after them are left out.
            (True, {"141 to 149 bpm": 1644.0, "above": 0.0}),
            (False, {"141 to 149 bpm": 1649.0, "above": 150.0}),
        ],
    )
    def test_a_high_start_at_an_unchanged_speed_is_left_out_on_foot_only(self, on_foot, expected):
        heart_rate = _wave(150, 185, 3, 40) + _wave(1650, 145, 4, 200)
        samples = _samples(list(range(1800)), speed=[3.0] * 1800, heart_rate=heart_rate)

        result = effort.effort_of(samples, on_foot=on_foot)

        assert (result.hr_min_bpm, result.hr_rejected) == (141, False)
        seconds = result.hr_seconds
        assert seconds is not None
        assert {"141 to 149 bpm": sum(seconds[:9]), "above": sum(seconds[9:])} == expected

    @pytest.mark.parametrize("field", ["hr_seconds", "hr_moving_seconds"])
    def test_a_heart_rate_that_follows_the_cadence_keeps_all_its_seconds(self, field):
        # 800 s between 135 and 145 bpm, then 400 s one beat above the cadence, between 163 and 179.
        cadence = _wave(1200, 170, 8, 120)
        heart_rate = _wave(800, 140, 5, 200) + [steps + 1 for steps in cadence[800:]]
        samples = _samples(list(range(1200)), speed=[3.0] * 1200, heart_rate=heart_rate, cadence=cadence)

        result = effort.effort_of(samples, on_foot=True)

        assert (result.hr_min_bpm, result.hr_rejected) == (135, False)
        seconds = getattr(result, field)
        assert {"135 to 145 bpm": sum(seconds[:11]), "above": sum(seconds[11:])} == {
            "135 to 145 bpm": 800.0,
            "above": 399.0,
        }

    def test_a_heart_rate_missing_for_most_of_the_recording_is_rejected(self):
        samples = _samples(list(range(1000)), heart_rate=[150.0] * 300 + [None] * 700, speed=[3.0] * 1000)

        result = effort.effort_of(samples, on_foot=True)

        assert (result.hr_min_bpm, result.hr_seconds, result.hr_rejected) == (None, None, True)
        assert result.normalized_graded_speed == pytest.approx(3.0)

    def test_a_single_reading_is_rejected(self):
        samples = _samples(list(range(100)), heart_rate=[150.0] + [None] * 99, speed=[3.0] * 100)

        result = effort.effort_of(samples, on_foot=True)

        assert (result.hr_min_bpm, result.hr_seconds, result.hr_rejected) == (None, None, True)

    @pytest.mark.parametrize("heart_rate", [None, [0.0] * 100, [None] * 100])
    def test_samples_without_a_reading_are_not_rejected(self, heart_rate):
        samples = _samples(list(range(100)), heart_rate=heart_rate, speed=[3.0] * 100)

        result = effort.effort_of(samples, on_foot=True)

        assert (result.hr_min_bpm, result.hr_seconds, result.hr_rejected) == (None, None, False)
        assert result.normalized_graded_speed == pytest.approx(3.0)

    def test_the_recorded_time_is_the_one_of_the_histogram_when_every_sample_has_a_heart_rate(self):
        result = effort.effort_of(_samples(list(range(100)), heart_rate=[150.0] * 100), on_foot=True)

        assert result.hr_seconds == (99.0,)
        assert result.recorded_seconds == 99.0

    # The reading before samples without a heart rate holds for 15 s through them, the one before a dropout does not.
    @pytest.mark.parametrize(("missing", "held"), [(0.0, 159.0), (None, 173.0)])
    def test_a_gap_in_the_heart_rate_shortens_the_histogram_and_not_the_recorded_time(self, missing, held):
        heart_rate = [150.0] * 60 + [missing] * 40 + [150.0] * 100

        result = effort.effort_of(_samples(list(range(200)), heart_rate=heart_rate), on_foot=True)

        assert result.hr_seconds == (held,)
        assert result.recorded_seconds == 199.0

    @pytest.mark.parametrize(("step", "pause", "counted"), [(1, 10, 10), (1, 900, 15), (10, 25, 25), (10, 900, 30)])
    def test_a_pause_adds_no_more_than_the_threshold_to_the_recorded_time(self, step, pause, counted):
        before = [step * i for i in range(100)]
        after = [before[-1] + pause + step * i for i in range(100)]

        result = effort.effort_of(_samples(before + after, heart_rate=[150.0] * 200), on_foot=True)

        assert result.recorded_seconds == 2 * 99 * step + counted

    @pytest.mark.parametrize("heart_rate", [None, [0.0] * 100, [None] * 100, [150.0] * 30 + [None] * 70])
    def test_there_is_no_recorded_time_without_a_histogram(self, heart_rate):
        result = effort.effort_of(_samples(list(range(100)), heart_rate=heart_rate, speed=[3.0] * 100), on_foot=True)

        assert (result.hr_seconds, result.recorded_seconds) == (None, None)

    # At a sample every 20 s the pause threshold is 60 s, above its 15 s minimum.
    @pytest.mark.parametrize("step", [1, 20])
    @pytest.mark.parametrize(("share", "rejected"), [(0.61, False), (0.59, True)])
    def test_a_heart_rate_is_kept_or_rejected_by_its_share_of_the_recorded_time(self, share, rejected, step):
        # A pause, so the recorded time is not the span of the samples; the readings end before it, one step each.
        before = [step * i for i in range(700)]
        seconds = before + [before[-1] + 1000 + step * i for i in range(300)]
        recorded = effort.effort_of(_samples(seconds, heart_rate=[150.0] * 1000), on_foot=True).recorded_seconds
        assert recorded is not None
        read = round(share * recorded / step)

        result = effort.effort_of(_samples(seconds, heart_rate=[150.0] * read + [0.0] * (1000 - read)), on_foot=True)

        assert result.hr_rejected is rejected
        assert result.recorded_seconds == (None if rejected else recorded)


class TestEffortOfPacedHeartRate:
    """The grade-adjusted meters covered at each heart rate, and the seconds they were covered in."""

    def test_a_constant_speed_at_a_constant_heart_rate(self):
        result = effort.effort_of(_samples(list(range(60)), speed=[3.0] * 60, heart_rate=[150.0] * 60), on_foot=True)

        assert result.hr_graded_meters == pytest.approx((177.0,))
        assert result.hr_moving_seconds == (59.0,)

    def test_each_heart_rate_has_its_own_meters_and_seconds(self):
        samples = _samples(list(range(200)), speed=[2.5] * 100 + [3.5] * 100, heart_rate=[140.0] * 100 + [150.0] * 100)

        result = effort.effort_of(samples, on_foot=True)

        assert result.hr_min_bpm == 140
        assert result.hr_graded_meters == pytest.approx((250.0, *[0.0] * 9, 346.5))
        assert result.hr_moving_seconds == (100.0, *[0.0] * 9, 99.0)

    def test_a_climb_counts_for_more_meters_than_it_covers(self):
        samples = dataclasses.replace(_run(120, 3.0, 0.1), heart_rate=[150.0] * 120)

        result = effort.effort_of(samples, on_foot=True)

        # 357 m covered, each costing 1.6578 times a flat one.
        assert result.hr_graded_meters == pytest.approx((591.83,), rel=1e-3)
        assert result.hr_moving_seconds == (119.0,)

    def test_a_heart_rate_dropout_has_neither_meters_nor_seconds(self):
        # Longer than the gaps the cleaning fills, and run faster than the rest.
        samples = _samples(
            list(range(200)),
            speed=[3.0] * 60 + [5.0] * 40 + [3.0] * 100,
            heart_rate=[150.0] * 60 + [0.0] * 40 + [150.0] * 100,
        )

        result = effort.effort_of(samples, on_foot=True)

        assert result.hr_seconds == (159.0,)
        assert result.hr_graded_meters == pytest.approx((477.0,))
        assert result.hr_moving_seconds == (159.0,)

    def test_a_steep_descent_walked_slowly_is_moving(self):
        # 0.8 m/s is above the moving speed minimum; adjusted for the 20 % descent it is 0.4 m/s, below it.
        samples = dataclasses.replace(_run(120, 0.8, -0.2), heart_rate=[110.0] * 120)

        result = effort.effort_of(samples, on_foot=True)

        assert result.hr_graded_meters == pytest.approx((47.6,), rel=1e-3)
        assert result.hr_moving_seconds == (119.0,)

    def test_a_sample_every_five_seconds_counts_for_the_five_seconds_it_holds(self):
        samples = _samples(
            [5 * i for i in range(20)], speed=[2.0] * 10 + [3.0] * 10, heart_rate=[140.0] * 10 + [141.0] * 10
        )

        result = effort.effort_of(samples, on_foot=True)

        assert (result.hr_min_bpm, result.hr_seconds) == (140, (50.0, 45.0))
        assert result.hr_graded_meters == pytest.approx((100.0, 135.0))
        assert result.hr_moving_seconds == (50.0, 45.0)

    def test_a_faulty_reading_has_no_place_of_its_own(self):
        heart_rate = [150.0] * 100
        heart_rate[50:55] = [220.0] * 5
        samples = _samples(list(range(100)), speed=[3.0] * 100, heart_rate=heart_rate)

        result = effort.effort_of(samples, on_foot=True)

        assert (result.hr_min_bpm, result.hr_seconds) == (150, (99.0,))
        assert result.hr_graded_meters == pytest.approx((297.0,))
        assert result.hr_moving_seconds == (99.0,)

    def test_time_stopped_or_without_a_speed_counts_in_the_histogram_only(self):
        # At 140 bpm: 15 s of slow drift below the moving speed, 15 s without a speed, then 10 s at 2 m/s.
        samples = _samples(
            list(range(200)),
            speed=[3.0] * 100 + [0.1] * 15 + [None] * 15 + [2.0] * 10 + [3.0] * 60,
            heart_rate=[150.0] * 100 + [140.0] * 40 + [150.0] * 60,
        )

        result = effort.effort_of(samples, on_foot=True)

        assert result.hr_seconds == (40.0, *[0.0] * 9, 159.0)
        assert result.hr_graded_meters == pytest.approx((20.0, *[0.0] * 9, 477.0))
        assert result.hr_moving_seconds == (10.0, *[0.0] * 9, 159.0)

    def test_a_heart_rate_never_held_moving_still_has_its_place(self):
        samples = _samples(
            list(range(100)), speed=[0.0] * 40 + [3.0] * 60, heart_rate=[140.0] * 40 + [142.0] * 40 + [141.0] * 20
        )

        result = effort.effort_of(samples, on_foot=True)

        assert (result.hr_min_bpm, result.hr_seconds) == (140, (40.0, 19.0, 40.0))
        assert result.hr_graded_meters == pytest.approx((0.0, 57.0, 120.0))
        assert result.hr_moving_seconds == (0.0, 19.0, 40.0)

    @pytest.mark.parametrize("speed", [None, [None] * 60, [0.0] * 60])
    def test_there_are_none_without_a_moving_speed(self, speed):
        result = effort.effort_of(_samples(list(range(60)), speed=speed, heart_rate=[150.0] * 60), on_foot=True)

        assert result.hr_seconds == (59.0,)
        assert (result.hr_graded_meters, result.hr_moving_seconds) == (None, None)

    @pytest.mark.parametrize("heart_rate", [None, [None] * 100, [150.0] * 30 + [None] * 70])
    def test_there_are_none_without_a_usable_heart_rate(self, heart_rate):
        result = effort.effort_of(_samples(list(range(100)), speed=[3.0] * 100, heart_rate=heart_rate), on_foot=True)

        assert (result.hr_seconds, result.hr_graded_meters, result.hr_moving_seconds) == (None, None, None)

    def test_there_are_none_off_foot(self):
        result = effort.effort_of(_samples(list(range(60)), speed=[8.0] * 60, heart_rate=[150.0] * 60), on_foot=False)

        assert result.hr_seconds == (59.0,)
        assert (result.hr_graded_meters, result.hr_moving_seconds) == (None, None)
