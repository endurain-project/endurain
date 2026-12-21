"""Cleaning of the heart rate a training effort is counted from."""

import math

import pytest

import modules.activities.activity_streams.heart_rate_quality as heart_rate_quality


def _clean(heart_rate, *, step=1, speed=None, on_foot=True):
    """Clean a heart rate sampled every ``step`` seconds."""
    return heart_rate_quality.usable_heart_rate(
        [round(i * step * 1000) for i in range(len(heart_rate))],
        heart_rate,
        speed=speed,
        on_foot=on_foot,
    )


def _wave(count, middle, height, period, step=1):
    """Return a whole-number sine wave sampled every ``step`` seconds."""
    return [float(round(middle + height * math.sin(2 * math.pi * i * step / period))) for i in range(count)]


class TestCleanRecording:
    def test_a_clean_heart_rate_is_unchanged(self):
        heart_rate = _wave(1800, 150, 12, 240)

        assert _clean(heart_rate, speed=_wave(1800, 3, 1, 100)) == heart_rate

    def test_a_steep_rise_that_lasts_is_kept(self):
        heart_rate = [110.0] * 50 + [110.0 + 2 * i for i in range(30)] + [170.0] * 50

        assert _clean(heart_rate) == heart_rate

    def test_a_heart_rate_without_a_reading_is_not_refused(self):
        assert _clean([None, 0.0, None]) == [None, 0.0, None]
        assert _clean([]) == []


class TestJumps:
    def test_a_short_jump_is_replaced_by_the_rate_around_it(self):
        heart_rate = [140.0] * 100
        heart_rate[50:55] = [200.0] * 5

        assert _clean(heart_rate) == pytest.approx([140.0] * 100)

    def test_a_jump_is_found_at_another_sampling_rate(self):
        heart_rate = [140.0] * 60
        heart_rate[30] = 60.0

        assert _clean(heart_rate, step=5) == pytest.approx([140.0] * 60)

    def test_a_jump_is_found_in_samples_faster_than_a_second(self):
        heart_rate = [140.0] * 400
        heart_rate[200:212] = [200.0] * 12

        assert _clean(heart_rate, step=0.25) == pytest.approx([140.0] * 400)


#: A rise of about 2.3 bpm a second, from 121 to 156, as at the start of a track repetition.
_RISE = [float(round(121 + 35 * i / 15)) for i in range(16)]


class TestJumpsAtTheEdges:
    def test_a_rise_at_the_start_of_an_effort_is_kept(self):
        heart_rate = _RISE + [156.0] * 120

        assert _clean(heart_rate) == heart_rate

    def test_a_rise_at_the_end_of_an_effort_is_kept(self):
        heart_rate = [121.0] * 120 + _RISE

        assert _clean(heart_rate) == heart_rate

    @pytest.mark.parametrize("at", [5, -6])
    def test_a_jump_near_an_edge_is_replaced_by_the_rate_around_it(self, at):
        heart_rate = [146.0] * 120
        heart_rate[at] = 60.0

        assert _clean(heart_rate) == pytest.approx([146.0] * 120)

    def test_intervals_are_kept(self):
        rise = [140.0 + round(25 * t / 30) for t in range(30)]
        heart_rate = (rise + [165.0 - round(25 * t / 30) for t in range(30)]) * 10
        speed = ([4.5] * 30 + [2.5] * 30) * 10

        assert _clean(heart_rate, speed=speed) == heart_rate


class TestGaps:
    def test_a_short_gap_is_filled_along_a_line(self):
        heart_rate = [120.0] * 60 + [None] * 9 + [0.0] * 10 + [140.0] * 60

        cleaned = _clean(heart_rate)

        assert cleaned is not None
        assert cleaned[60:79] == pytest.approx([120.0 + i for i in range(1, 20)])

    def test_a_long_gap_stays_empty(self):
        heart_rate = [120.0] * 100 + [0.0] * 31 + [140.0] * 100

        assert _clean(heart_rate) == heart_rate

    def test_a_negative_reading_is_a_dropout(self):
        cleaned = _clean([120.0] * 60 + [-1.0] + [120.0] * 60)

        assert cleaned == [120.0] * 121

    def test_dropouts_before_the_first_and_after_the_last_reading_stay_empty(self):
        heart_rate = [0.0] * 5 + [120.0] * 50 + [0.0] * 5

        assert _clean(heart_rate) == heart_rate


class TestSteadyRates:
    @pytest.mark.parametrize("on_foot", [True, False])
    def test_a_rate_that_holds_one_value_is_kept_while_the_speed_varies(self, on_foot):
        heart_rate = _wave(400, 150, 10, 90) + [150.0] * 120 + _wave(400, 150, 10, 90)

        assert _clean(heart_rate, speed=_wave(920, 5, 2, 50), on_foot=on_foot) == heart_rate

    @pytest.mark.parametrize("speed", [None, [3.0] * 300, [0.0] * 300])
    def test_a_steady_rate_is_kept_without_a_varying_speed(self, speed):
        assert _clean([150.0] * 300, speed=speed) == [150.0] * 300


class TestDryStrap:
    _HIGH_START = _wave(150, 185, 3, 40) + _wave(1650, 145, 4, 200)

    def test_a_high_start_at_an_unchanged_speed_is_dropped(self):
        cleaned = _clean(self._HIGH_START, speed=[3.0] * 1800)

        assert cleaned is not None
        assert set(cleaned[:140]) == {0.0}
        assert cleaned[160:] == self._HIGH_START[160:]

    @pytest.mark.parametrize("step", [1, 5])
    def test_a_high_start_is_found_at_any_sampling_rate(self, step):
        cleaned = _clean(self._HIGH_START[::step], step=step, speed=[3.0] * (1800 // step))

        assert cleaned is not None
        assert cleaned[60 // step] == 0.0

    def test_a_high_start_at_a_faster_speed_is_kept(self):
        assert _clean(self._HIGH_START, speed=[4.0] * 150 + [3.0] * 1650) == self._HIGH_START

    def test_a_high_start_is_kept_without_a_speed_or_off_foot(self):
        assert _clean(self._HIGH_START) == self._HIGH_START
        assert _clean(self._HIGH_START, speed=[8.0] * 1800, on_foot=False) == self._HIGH_START


class TestCoverage:
    @pytest.mark.parametrize(("usable", "kept"), [(590, False), (610, True)])
    def test_the_rate_is_unusable_under_the_minimum_share_of_the_recording(self, usable, kept):
        heart_rate = [150.0] * usable + [0.0] * (1001 - usable)

        assert (_clean(heart_rate) is not None) is kept

    def test_the_time_recorded_without_the_sensor_counts(self):
        assert _clean([150.0] * 300 + [None] * 700) is None

    def test_a_pause_is_not_recorded_time(self):
        offsets_ms = [i * 1000 for i in range(100)] + [(4000 + i) * 1000 for i in range(100)]

        cleaned = heart_rate_quality.usable_heart_rate(offsets_ms, [150.0] * 200, speed=None, on_foot=True)

        assert cleaned == [150.0] * 200
