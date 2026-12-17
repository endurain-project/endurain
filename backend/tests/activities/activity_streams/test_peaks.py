"""The best efforts of an activity's samples: each peak on a series whose answer can be worked out by hand."""

import pytest

import modules.activities.activity_streams.contracts as stream_contracts
import modules.activities.activity_streams.peaks as peaks

_20_MIN = 20 * 60
_45_MIN = 45 * 60
_60_MIN = 60 * 60


def _samples(seconds: list[float], **channels: list[float | None]) -> stream_contracts.ParsedSamples:
    """Samples at the given seconds from the start."""
    return stream_contracts.ParsedSamples(offsets_ms=[round(second * 1000) for second in seconds], **channels)


def _every_second(count: int, **channels: list[float | None]) -> stream_contracts.ParsedSamples:
    """Samples one second apart from 0 to ``count - 1`` seconds."""
    return _samples(list(range(count)), **channels)


class TestHeartRate:
    def test_the_best_five_seconds_is_the_harder_part(self):
        samples = _every_second(11, heart_rate=[100.0] * 5 + [160.0] * 6)

        assert peaks.peaks_of(samples).heart_rate_5s == 160.0

    def test_a_one_sample_spike_is_averaged_with_the_seconds_around_it(self):
        heart_rate = [100.0] * 30
        heart_rate[10] = 200.0

        result = peaks.peaks_of(_every_second(30, heart_rate=heart_rate))

        assert result.heart_rate_5s == pytest.approx(120.0)

    def test_the_twenty_minute_peak_is_the_hard_stretch_of_the_activity(self):
        samples = _every_second(_20_MIN + 101, heart_rate=[100.0] * 100 + [150.0] * (_20_MIN + 1))

        result = peaks.peaks_of(samples)

        assert result.heart_rate_20m == pytest.approx(150.0)
        assert result.heart_rate_60m is None

    def test_the_sixty_minute_peak_needs_an_hour(self):
        result = peaks.peaks_of(_every_second(_60_MIN + 1, heart_rate=[140.0] * (_60_MIN + 1)))

        assert result.heart_rate_60m == pytest.approx(140.0)

    def test_a_sample_without_a_heart_rate_is_skipped_and_the_value_before_it_holds(self):
        heart_rate = [150.0 if second % 2 == 0 else None for second in range(11)]

        assert peaks.peaks_of(_every_second(11, heart_rate=heart_rate)).heart_rate_5s == 150.0

    def test_a_dropout_ends_the_segment_so_no_window_spans_it(self):
        heart_rate = [150.0, 150.0, 150.0, 0.0, 150.0, 150.0, 150.0]

        assert peaks.peaks_of(_every_second(7, heart_rate=heart_rate)).heart_rate_5s is None

    def test_a_dropout_is_not_part_of_either_side_and_the_best_segment_wins(self):
        heart_rate = [150.0] * 6 + [0.0] + [100.0] * 6

        assert peaks.peaks_of(_every_second(13, heart_rate=heart_rate)).heart_rate_5s == 150.0

    def test_a_pause_ends_the_segment_so_no_window_spans_it(self):
        seconds = [0, 1, 2, 200, 201, 202]

        result = peaks.peaks_of(_samples(seconds, heart_rate=[150.0] * 6))

        assert result.heart_rate_5s is None

    def test_the_best_segment_wins_over_a_pause(self):
        seconds = [*range(6), *range(200, 206)]

        result = peaks.peaks_of(_samples(seconds, heart_rate=[100.0] * 6 + [150.0] * 6))

        assert result.heart_rate_5s == 150.0


class TestPower:
    def test_the_twenty_minute_power_is_the_best_stretch(self):
        samples = _every_second(_20_MIN + 101, power=[100.0] * 100 + [250.0] * (_20_MIN + 1))

        result = peaks.peaks_of(samples)

        assert result.power_20m == pytest.approx(250.0)

    def test_a_power_of_zero_counts(self):
        result = peaks.peaks_of(_every_second(_20_MIN + 1, power=[0.0] * (_20_MIN + 1)))

        assert result.power_20m == 0.0

    def test_the_normalized_power_of_a_steady_hour_is_that_power(self):
        result = peaks.peaks_of(_every_second(_60_MIN + 1, power=[200.0] * (_60_MIN + 1)))

        assert result.normalized_power_60m == pytest.approx(200.0)
        assert result.power_20m == pytest.approx(200.0)

    def test_the_normalized_power_needs_an_hour(self):
        result = peaks.peaks_of(_every_second(_60_MIN - 100, power=[200.0] * (_60_MIN - 100)))

        assert result.normalized_power_60m is None

    def test_a_pause_ends_the_segment_for_the_power_too(self):
        seconds = [*range(_20_MIN), *range(_20_MIN + 400, 2 * _20_MIN + 400)]

        result = peaks.peaks_of(_samples(seconds, power=[200.0] * len(seconds)))

        assert result.power_20m is None


class TestSpeed:
    def test_the_forty_five_minute_speed_is_the_best_stretch(self):
        samples = _every_second(_45_MIN + 101, speed=[2.0] * 100 + [3.0] * (_45_MIN + 1))

        assert peaks.peaks_of(samples).speed_45m == pytest.approx(3.0)

    def test_a_speed_of_zero_counts(self):
        result = peaks.peaks_of(_every_second(_45_MIN + 1, speed=[0.0] * (_45_MIN + 1)))

        assert result.speed_45m == 0.0


class TestWhatIsMissing:
    def test_a_channel_the_activity_does_not_have_gives_none_for_its_peaks(self):
        result = peaks.peaks_of(_every_second(11, heart_rate=[150.0] * 11))

        assert (result.power_20m, result.normalized_power_60m, result.speed_45m) == (None, None, None)

    def test_samples_without_any_of_the_channels_have_no_peaks(self):
        result = peaks.peaks_of(_every_second(30, elevation=[10.0] * 30))

        assert result == stream_contracts.ActivityPeaks(None, None, None, None, None, None)

    def test_samples_without_any_instant_have_no_peaks(self):
        result = peaks.peaks_of(stream_contracts.ParsedSamples(offsets_ms=[]))

        assert result == stream_contracts.ActivityPeaks(None, None, None, None, None, None)

    def test_an_activity_shorter_than_a_window_has_no_peak_for_it(self):
        samples = _every_second(100, heart_rate=[150.0] * 100, power=[200.0] * 100, speed=[3.0] * 100)

        result = peaks.peaks_of(samples)

        assert result.heart_rate_5s == 150.0
        assert (
            result.heart_rate_20m,
            result.heart_rate_60m,
            result.power_20m,
            result.normalized_power_60m,
            result.speed_45m,
        ) == (None, None, None, None, None)


class TestAStretchExactlyAsLongAsItsWindow:
    @pytest.mark.parametrize(
        ("field", "channel", "window_seconds", "start_ms"),
        [
            ("heart_rate_5s", "heart_rate", 5, 123_629),
            ("power_20m", "power", _20_MIN, 857_421),
            ("normalized_power_60m", "power", _60_MIN, 496_507),
            ("speed_45m", "speed", _45_MIN, 1_420_726),
        ],
    )
    def test_gives_its_peak_wherever_it_starts(self, field, channel, window_seconds, start_ms):
        # Starting at these milliseconds, the stretch's seconds measured from the activity start no longer add up to
        # the window exactly in floating point.
        count = window_seconds + 1
        samples = stream_contracts.ParsedSamples(
            offsets_ms=[start_ms + second * 1000 for second in range(count)], **{channel: [150.0] * count}
        )

        assert getattr(peaks.peaks_of(samples), field) == pytest.approx(150.0)
