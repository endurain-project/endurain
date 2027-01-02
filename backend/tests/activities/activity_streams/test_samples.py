"""Pure maths of the columnar samples: converting stored waypoint streams, downsampling and deriving pace."""

import uuid

import pydantic
import pytest

import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as stream_contracts
import modules.activities.activity_streams.samples as samples
import modules.activities.activity_streams.schema as activity_streams_schema


def _series(**channels):
    return stream_contracts.ParsedSamples(**channels)


class TestDownsample:
    def test_a_series_not_longer_than_the_bound_is_returned_unchanged(self):
        series = _series(offsets_ms=[0, 1000, 2000], heart_rate=[1.0, 2.0, 3.0])

        assert samples.downsample(series, 3) is series
        assert samples.downsample(series, 10) is series

    def test_samples_are_averaged_per_equal_time_bucket_over_the_first_to_last_offset(self):
        # Span 0..9000 in 3 buckets of 3000 ms: [0, 3000), [3000, 6000), [6000, 9000].
        series = _series(
            offsets_ms=[0, 1000, 2000, 3000, 4000, 5000, 6000, 7000, 8000, 9000],
            heart_rate=[100.0, 110.0, 120.0, 130.0, 140.0, 150.0, 160.0, 170.0, 180.0, 190.0],
            speed=[1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0],
        )

        result = samples.downsample(series, 3)

        assert result.offsets_ms == [1000, 4000, 7500]
        assert result.heart_rate == [110.0, 140.0, 175.0]
        assert result.speed == [2.0, 5.0, 8.5]
        assert result.power is None

    def test_the_mean_offset_is_rounded_to_a_whole_millisecond(self):
        series = _series(offsets_ms=[0, 1, 2, 10], heart_rate=[1.0, 2.0, 3.0, 4.0])

        result = samples.downsample(series, 2)

        # Buckets of 5 ms: [0, 5) holds 0, 1, 2 (mean 1); [5, 10] holds 10.
        assert result.offsets_ms == [1, 10]
        assert samples.downsample(_series(offsets_ms=[0, 1, 4, 10], heart_rate=[1.0] * 4), 2).offsets_ms == [2, 10]

    def test_a_pause_leaves_empty_buckets_that_are_dropped(self):
        series = _series(offsets_ms=[0, 1000, 2000, 100000], heart_rate=[10.0, 20.0, 30.0, 40.0])

        result = samples.downsample(series, 3)

        assert result.offsets_ms == [1000, 100000]
        assert result.heart_rate == [20.0, 40.0]

    def test_a_channel_is_averaged_over_the_samples_that_have_it_and_is_none_where_a_bucket_has_none(self):
        series = _series(
            offsets_ms=[0, 1000, 2000, 3000],
            heart_rate=[100.0, None, None, 140.0],
            power=[None, None, 300.0, 400.0],
        )

        result = samples.downsample(series, 2)

        assert result.heart_rate == [100.0, 140.0]
        assert result.power == [None, 350.0]

    def test_a_heart_rate_of_zero_is_a_dropout_and_is_left_out_of_the_mean(self):
        series = _series(
            offsets_ms=[0, 1000, 2000, 3000], heart_rate=[0.0, 100.0, 0.0, 0.0], power=[0.0, 100.0, 0.0, 0.0]
        )

        result = samples.downsample(series, 2)

        assert result.heart_rate == [100.0, None]
        assert result.power == [50.0, 0.0]

    def test_a_bucket_with_no_value_for_a_channel_is_none(self):
        series = _series(offsets_ms=[0, 1000, 2000, 3000], heart_rate=[100.0, 110.0, None, None])

        assert samples.downsample(series, 2).heart_rate == [105.0, None]

    def test_latitude_and_longitude_are_averaged_together_over_the_samples_that_have_both(self):
        series = _series(
            offsets_ms=[0, 1000, 2000, 3000],
            latitude=[10.0, 20.0, None, 40.0],
            longitude=[1.0, None, 3.0, 4.0],
        )

        result = samples.downsample(series, 2)

        assert result.latitude == [10.0, 40.0]
        assert result.longitude == [1.0, 4.0]

    def test_the_distance_of_a_bucket_is_the_mean_of_its_samples_and_still_rises(self):
        series = _series(offsets_ms=[0, 1000, 2000, 3000], distance=[0.0, 4.0, 10.0, 20.0])

        assert samples.downsample(series, 2).distance == [2.0, 15.0]

    def test_the_result_never_holds_more_than_the_bound(self):
        offsets = list(range(0, 100_000, 7))
        series = _series(offsets_ms=offsets, speed=[float(i % 5) for i in range(len(offsets))])

        for bound in (2, 3, 10, 999):
            result = samples.downsample(series, bound)
            assert len(result.offsets_ms) <= bound
            assert result.offsets_ms == sorted(result.offsets_ms)
            assert result.speed is not None
            assert len(result.speed) == len(result.offsets_ms)

    def test_samples_all_on_one_instant_collapse_to_one_sample(self):
        series = _series(offsets_ms=[500, 500, 500], heart_rate=[1.0, 2.0, 3.0])

        result = samples.downsample(series, 2)

        assert (result.offsets_ms, result.heart_rate) == ([500], [2.0])


class TestPace:
    def test_pace_is_the_reciprocal_of_a_speed_above_zero_and_none_elsewhere(self):
        assert samples.pace_from_speed([4.0, 0.0, None, 2.0, -1.0]) == [0.25, None, None, 0.5, None]


def test_downsampling_across_the_antimeridian_stays_on_it():
    crossing = stream_contracts.ParsedSamples(
        offsets_ms=[0, 1000, 2000, 3000],
        latitude=[0.0, 0.0, 0.0, 0.0],
        longitude=[179.9999, -179.9999, -179.9997, -179.9995],
    )

    result = samples.downsample(crossing, 2)

    assert [abs(value) for value in result.longitude] == pytest.approx([180.0, 179.9996])
    assert result.longitude[1] < 0


class TestArchivedSamples:
    @pytest.mark.parametrize(
        "channels",
        [
            {"heart_rate": [float("nan")]},
            {"elevation": [float("inf")]},
            {"latitude": [91.0], "longitude": [0.0]},
            {"latitude": [0.0], "longitude": [-181.0]},
        ],
    )
    def test_values_no_recording_can_hold_are_refused(self, channels):
        with pytest.raises(pydantic.ValidationError):
            activity_streams_schema.ActivitySamplesArchive(activity_id=uuid.uuid4(), offsets_ms=[0], **channels)

    def test_more_samples_than_a_file_may_hold_are_refused(self, monkeypatch):
        monkeypatch.setattr(activity_streams_constants, "MAX_SAMPLES_PER_ACTIVITY", 2)

        with pytest.raises(pydantic.ValidationError):
            activity_streams_schema.ActivitySamplesArchive(activity_id=uuid.uuid4(), offsets_ms=[0, 1, 2])

    @pytest.mark.parametrize(
        "fields",
        [
            {"offsets_ms": [5000, 0, 3000]},
            {"offsets_ms": [10**12]},
            {"offsets_ms": [-(2**31) - 1]},
            {"offsets_ms": []},
            {"offsets_ms": [0, 1000], "heart_rate": [1e300, 100.0]},
            {"offsets_ms": [0, 1000], "power": [-1e300, 100.0]},
        ],
    )
    def test_a_timeline_or_value_the_columns_cannot_hold_is_refused(self, fields):
        with pytest.raises(pydantic.ValidationError):
            activity_streams_schema.ActivitySamplesArchive(activity_id=uuid.uuid4(), **fields)

    def test_several_samples_at_one_offset_are_accepted_as_a_legacy_stream_converts_to_them(self):
        archive = activity_streams_schema.ActivitySamplesArchive(
            activity_id=uuid.uuid4(), offsets_ms=[-(2**31), 0, 0, 2**31 - 1], heart_rate=[1.0, 2.0, 3.0, 3.4e38]
        )

        assert archive.to_samples().offsets_ms == [-(2**31), 0, 0, 2**31 - 1]


class TestTrimSamples:
    def test_only_the_samples_within_the_window_are_kept(self):
        series = stream_contracts.ParsedSamples(
            offsets_ms=[0, 1000, 2000, 3000, 4000],
            heart_rate=[100.0, 110.0, 120.0, 130.0, 140.0],
            latitude=[1.0, 2.0, 3.0, 4.0, 5.0],
            longitude=[10.0, 20.0, 30.0, 40.0, 50.0],
        )

        trimmed = samples.trim_samples(series, keep_from_ms=1000, keep_to_ms=3000)

        assert trimmed is not None
        assert trimmed.offsets_ms == [0, 1000, 2000]
        assert trimmed.heart_rate == [110.0, 120.0, 130.0]
        assert trimmed.latitude == [2.0, 3.0, 4.0]
        assert trimmed.longitude == [20.0, 30.0, 40.0]

    def test_offsets_are_counted_from_the_first_kept_sample_so_a_trimmed_activity_starts_at_zero(self):
        series = stream_contracts.ParsedSamples(offsets_ms=[0, 1000, 2000, 5000], speed=[1.0, 2.0, 3.0, 4.0])

        trimmed = samples.trim_samples(series, keep_from_ms=2000, keep_to_ms=5000)

        assert trimmed is not None
        assert trimmed.offsets_ms == [0, 3000]

    def test_a_channel_the_activity_does_not_have_stays_absent(self):
        series = stream_contracts.ParsedSamples(offsets_ms=[0, 1000], heart_rate=[100.0, 110.0])

        trimmed = samples.trim_samples(series, keep_from_ms=0, keep_to_ms=1000)

        assert trimmed is not None
        assert trimmed.power is None
        assert trimmed.latitude is None

    def test_a_bound_inside_a_sample_run_keeps_the_whole_run_at_the_same_offset(self):
        series = stream_contracts.ParsedSamples(
            offsets_ms=[0, 1000, 1000, 1000, 2000], heart_rate=[100.0, 110.0, 120.0, 130.0, 140.0]
        )

        trimmed = samples.trim_samples(series, keep_from_ms=1000, keep_to_ms=1000)

        assert trimmed is not None
        assert trimmed.offsets_ms == [0, 0, 0]
        assert trimmed.heart_rate == [110.0, 120.0, 130.0]

    def test_the_window_edges_need_not_line_up_with_a_sample(self):
        series = stream_contracts.ParsedSamples(offsets_ms=[0, 1000, 2000, 3000], speed=[1.0, 2.0, 3.0, 4.0])

        trimmed = samples.trim_samples(series, keep_from_ms=500, keep_to_ms=2500)

        assert trimmed is not None
        assert trimmed.offsets_ms == [0, 1000]

    def test_a_window_outside_the_recording_keeps_nothing(self):
        series = stream_contracts.ParsedSamples(offsets_ms=[0, 1000], speed=[1.0, 2.0])

        assert samples.trim_samples(series, keep_from_ms=5000, keep_to_ms=6000) is None

    def test_a_trim_of_the_whole_recording_is_the_recording(self):
        series = stream_contracts.ParsedSamples(offsets_ms=[0, 1000], speed=[1.0, 2.0])

        assert samples.trim_samples(series, keep_from_ms=0, keep_to_ms=1000) is series

    def test_a_recording_that_does_not_start_at_zero_is_not_taken_as_untrimmed(self):
        """Only a series already counted from zero is its own trim, as rebasing would move it otherwise."""
        series = stream_contracts.ParsedSamples(offsets_ms=[1000, 2000], speed=[1.0, 2.0])

        trimmed = samples.trim_samples(series, keep_from_ms=0, keep_to_ms=2000)

        assert trimmed is not None
        assert trimmed.offsets_ms == [0, 1000]

    def test_the_distance_counter_is_counted_from_the_first_kept_sample(self):
        series = stream_contracts.ParsedSamples(offsets_ms=[0, 1000, 2000, 3000], distance=[0.0, 250.0, 500.0, None])

        trimmed = samples.trim_samples(series, keep_from_ms=1000, keep_to_ms=3000)

        assert trimmed is not None
        assert trimmed.distance == [0.0, 250.0, None]

    def test_a_window_beginning_on_a_sample_without_distance_counts_from_the_first_one_that_has_it(self):
        series = stream_contracts.ParsedSamples(offsets_ms=[0, 1000, 2000, 3000], distance=[0.0, None, 500.0, 800.0])

        trimmed = samples.trim_samples(series, keep_from_ms=1000, keep_to_ms=3000)

        # The counter is read from the first kept sample that holds one, which is how the analysis arrives at the
        # stretch's distance: served channel and stored distance stay the one figure rather than two.
        assert trimmed is not None
        assert trimmed.distance == [None, 0.0, 300.0]

    def test_an_empty_series_stays_empty(self):
        series = stream_contracts.ParsedSamples(offsets_ms=[])

        assert samples.trim_samples(series, keep_from_ms=0, keep_to_ms=1000) is None


class TestParsedSamples:
    @pytest.mark.parametrize(
        "fields",
        [
            {"offsets_ms": [5000, 0, 3000]},
            {"offsets_ms": [2**31]},
            {"offsets_ms": [0, 1000], "speed": [float("inf"), 1.0]},
            {"offsets_ms": [0, 1000], "temperature": [float("nan"), 1.0]},
            {"offsets_ms": [0, 1000], "elevation": [1e300, 1.0]},
        ],
    )
    def test_a_timeline_or_value_the_columns_cannot_hold_is_refused(self, fields):
        with pytest.raises(ValueError):
            stream_contracts.ParsedSamples(**fields)

    def test_no_samples_are_valid_as_the_empty_answer_of_an_activity_without_any(self):
        assert stream_contracts.ParsedSamples(offsets_ms=[]).offsets_ms == []
