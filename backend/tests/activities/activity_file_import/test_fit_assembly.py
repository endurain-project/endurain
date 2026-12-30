"""Tests that a FIT recording assembles into the right activities: totals, streams, laps and timezone."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pytest

import modules.activities.activity.constants as activity_constants
import modules.activities.activity_file_import.assembly as assembly
import modules.activities.activity_file_import.recording as recording
import modules.activities.computation as activities_computation
from tests.activities.activity_file_import import assembled
from tests.activities.activity_file_import.assembled import assemble_recording, make_recording, session

_OWNER_TZ = "UTC"
_START = datetime(2026, 6, 20, 8, 20, 3, tzinfo=UTC)
_STROKE = activity_constants.SwimStroke


def _summary(**overrides) -> recording.DeviceSummary:
    """Build a device summary of a 5006 s workout with the heart rate and calories the old fixture had."""
    values = {
        "total_elapsed_time": 5006.0,
        "total_timer_time": 5006.0,
        "avg_heart_rate": 145,
        "max_heart_rate": 177,
        "calories": 934,
    }
    values.update(overrides)
    return recording.DeviceSummary(**values)


def _rows(count: int, step: int = 10, **channels):
    """Build ``count`` sample rows ``step`` seconds apart; a channel given as a list is taken value by value."""
    return [
        {
            "time": _START + timedelta(seconds=i * step),
            **{key: (value[i] if isinstance(value, list) else value) for key, value in channels.items()},
        }
        for i in range(count)
    ]


def _assemble(rows=(), *, sport=None, summary=None, rec_fields=None, timezone=_OWNER_TZ, **session_fields):
    """Assemble one session and return its payload."""
    one = session(rows, sport=sport, summary=summary or _summary(), start_time=_START, **session_fields)
    (payload,) = assemble_recording(make_recording(one, **(rec_fields or {})), timezone=timezone)
    return payload


def _activity(*args, **kwargs):
    return _assemble(*args, **kwargs).activity


class TestIdentity:
    def test_numeric_manufacturer_and_model_are_carried_as_strings(self):
        # The FIT decoder stringifies an unmapped numeric id (Amazfit/Zepp); the decoder tests cover it.
        activity = _activity(rec_fields={"manufacturer": "339", "product": "4567"})

        assert activity.tracker_manufacturer == "339"
        assert activity.tracker_model == "4567"

    def test_missing_manufacturer_and_model_stay_none(self):
        activity = _activity()

        assert activity.tracker_manufacturer is None
        assert activity.tracker_model is None

    def test_the_files_heart_rate_source_is_carried(self):
        source = activity_constants.HeartRateSource.WRIST

        assert _activity(rec_fields={"heart_rate_source": source}).heart_rate_source is source

    def test_an_activity_without_heart_rate_has_no_heart_rate_source(self):
        activity = _activity(
            summary=_summary(avg_heart_rate=None, max_heart_rate=None),
            rec_fields={"heart_rate_source": activity_constants.HeartRateSource.EXTERNAL},
        )

        assert activity.average_hr is None
        assert activity.heart_rate_source is None


class TestHeartRate:
    def test_device_avg_and_max_win_over_the_samples(self):
        # One sensor-off zero, then real readings; the device reported its own values.
        rows = _rows(3, heart_rate=[0, 150, 160])
        activity = _activity(rows, summary=_summary(avg_heart_rate=103, max_heart_rate=160))

        assert activity.average_hr == 103
        assert activity.max_hr == 160

    def test_a_device_max_is_kept_when_only_the_average_is_missing(self):
        rows = _rows(3, heart_rate=[150, 160, 170])
        activity = _activity(rows, summary=_summary(avg_heart_rate=None, max_heart_rate=165))

        assert activity.average_hr == 155
        assert activity.max_hr == 165

    def test_without_device_values_the_samples_give_the_average_and_max_without_zeros(self):
        rows = _rows(4, heart_rate=[0, 150, 160, 170])
        activity = _activity(rows, summary=_summary(avg_heart_rate=None, max_heart_rate=None))

        # The dropout is left out with its time: 150 holds 10 s, 160 holds 10 s, 170 is last.
        assert activity.average_hr == 155
        assert activity.max_hr == 170

    def test_a_device_zero_is_a_dropout_and_the_samples_give_the_value(self):
        rows = _rows(3, heart_rate=[150, 160, 170])
        activity = _activity(rows, summary=_summary(avg_heart_rate=0, max_heart_rate=0))

        assert activity.average_hr == 155
        assert activity.max_hr == 170

    def test_the_stream_leaves_out_the_zero_dropout(self):
        payload = _assemble(_rows(3, heart_rate=[0, 150, 160]))

        assert assembled.values(payload, "heart_rate") == [150, 160]

    def test_device_values_are_kept_without_samples(self):
        activity = _activity()

        assert activity.average_hr == 145
        assert activity.max_hr == 177


class TestSpeed:
    def test_avg_speed_falls_back_to_distance_over_timer(self):
        activity = _activity(summary=_summary(distance=10012.0, total_timer_time=5006.0))

        # 10012 m / 5006 s = 2.0 m/s.
        assert activity.average_speed == 2.0

    def test_device_speed_samples_give_the_max_when_the_session_has_a_distance(self):
        rows = _rows(2, speed=[2.0, 4.0])
        activity = _activity(rows, summary=_summary(distance=10012.0))

        assert activity.max_speed == 4.0

    def test_without_a_distance_speed_and_max_speed_stay_none(self):
        """Without distance there is no pace to invert, so the average and maximum are missing, not 0."""
        payload = _assemble(_rows(2, speed=[2.0, 4.0]))

        assert payload.activity.average_speed is None
        assert payload.activity.max_speed is None
        assert assembled.values(payload, "speed") == [2.0, 4.0]

    def test_a_device_speed_of_zero_on_a_session_without_distance_is_no_speed(self):
        """A strength or HIIT session's device writes an average speed of 0; nothing was covered, so there is none."""
        activity = _activity(summary=_summary(distance=0.0, avg_speed=0.0, max_speed=0.0))

        assert activity.average_speed is None
        assert activity.max_speed is None

    def test_device_speed_is_used_verbatim(self):
        activity = _activity(summary=_summary(distance=10012.0, avg_speed=2.5, max_speed=6.0))

        assert activity.average_speed == 2.5
        assert activity.max_speed == 6.0

    def test_no_speed_stream_without_positions_and_device_speed(self):
        payload = _assemble(_rows(3, heart_rate=140))

        assert not assembled.has(payload, "speed")
        assert assembled.values(payload, "speed") == []
        assert assembled.pace(payload) == []


class TestCadence:
    def test_avg_and_max_fall_back_to_the_samples(self):
        activity = _activity(_rows(3, cadence=[80, 90, 100]))

        # The last sample holds no time: (80 * 10 + 90 * 10) / 20 = 85; the maximum is 100.
        assert activity.average_cad == 85
        assert activity.max_cad == 100

    def test_device_cadence_is_used_verbatim(self):
        activity = _activity(_rows(2, cadence=[80, 90]), summary=_summary(avg_cadence=88, max_cadence=95))

        assert activity.average_cad == 88
        assert activity.max_cad == 95

    def test_running_cadence_is_doubled_across_the_activity_the_stream_and_the_laps(self):
        lap = recording.Lap(
            start_time=_START,
            total_elapsed_time=20.0,
            avg_cadence=84,
            max_cadence=88,
            avg_fractional_cadence=0.5,
            max_fractional_cadence=0.0,
        )
        payload = _assemble(
            _rows(2, cadence=[84, 90]),
            sport="running",
            summary=_summary(
                avg_cadence=85, max_cadence=93, avg_fractional_cadence=0.328125, max_fractional_cadence=0.0
            ),
            laps=(lap,),
        )

        # (85 + 0.328125) * 2 = 170.66 -> 171 ; (93 + 0) * 2 = 186.
        assert payload.activity.average_cad == 171
        assert payload.activity.max_cad == 186
        assert assembled.values(payload, "cadence") == [168, 180]
        # (84 + 0.5) * 2 = 169 ; (88 + 0) * 2 = 176.
        assert payload.components["laps"][0]["avg_cadence"] == 169
        assert payload.components["laps"][0]["max_cadence"] == 176
        # The fraction is folded into avg/max_cadence above.
        assert payload.components["laps"][0]["avg_fractional_cadence"] is None
        assert payload.components["laps"][0]["max_fractional_cadence"] is None

    def test_running_zero_session_cadence_falls_back_to_the_samples(self):
        """A zero session cadence counts as missing, so the stream is used before doubling."""
        activity = _activity(
            _rows(3, cadence=[84, 90, 96]), sport="running", summary=_summary(avg_cadence=0, max_cadence=0)
        )

        # The time-weighted mean of 84 and 90 is 87, doubled to 174 ; 96 * 2 = 192.
        assert activity.average_cad == 174
        assert activity.max_cad == 192

    def test_every_running_type_is_doubled_whatever_the_value(self):
        """FIT running cadence is per-leg by format, so every running type is doubled."""
        payload = _assemble(
            _rows(2, cadence=[128, None]), sport="treadmill", summary=_summary(avg_cadence=130, max_cadence=140)
        )

        assert payload.activity.activity_type == "treadmill_run"
        assert payload.activity.average_cad == 260
        assert payload.activity.max_cad == 280
        # A sample with no cadence is not a stream point.
        assert assembled.values(payload, "cadence") == [256]

    def test_running_max_without_avg_is_still_doubled(self):
        activity = _activity(sport="running", summary=_summary(max_cadence=93))

        assert activity.average_cad is None
        assert activity.max_cad == 186

    @pytest.mark.parametrize("sport", ["walking", "hiking", "indoor_walking", "snowshoeing"])
    def test_walking_cadence_is_doubled_like_running(self, sport):
        lap = recording.Lap(start_time=_START, total_elapsed_time=20.0, avg_cadence=56, max_cadence=60)
        payload = _assemble(
            _rows(2, cadence=[55, 58]), sport=sport, summary=_summary(avg_cadence=56, max_cadence=60), laps=(lap,)
        )

        assert (payload.activity.average_cad, payload.activity.max_cad) == (112, 120)
        assert assembled.values(payload, "cadence") == [110, 116]
        assert (payload.components["laps"][0]["avg_cadence"], payload.components["laps"][0]["max_cadence"]) == (
            112,
            120,
        )

    def test_stream_fallback_cadence_is_rounded_to_integers(self):
        activity = _activity(_rows(4, cadence=[80, 85, 86, 86]), sport="cycling")

        # (80 + 85 + 86) / 3 = 83.67.
        assert activity.average_cad == 84
        assert activity.max_cad == 86

    def test_cycling_cadence_is_stored_as_rpm(self):
        activity = _activity(sport="cycling", summary=_summary(avg_cadence=88, max_cadence=110))

        assert activity.average_cad == 88
        assert activity.max_cad == 110


class TestElevation:
    def test_gain_and_loss_fall_back_to_the_altitude_samples(self):
        # Climb 100 -> 200, then descend to 100, long enough for the wider smoothing windows to retain the trend.
        altitudes = list(range(100, 200, 2)) + list(range(200, 100, -2))
        activity = _activity(_rows(len(altitudes), altitude=altitudes))

        assert activity.elevation_gain is not None
        assert activity.elevation_gain > 0
        assert activity.elevation_loss is not None
        assert activity.elevation_loss > 0

    def test_device_gain_and_loss_are_used_verbatim(self):
        activity = _activity(_rows(2, altitude=[100, 130]), summary=_summary(total_ascent=250, total_descent=240))

        assert activity.elevation_gain == 250
        assert activity.elevation_loss == 240

    def test_noisy_flat_altitude_without_a_device_total_gains_nothing(self):
        rng = np.random.default_rng(7)
        altitudes = [100.0 + float(rng.normal(0.0, 1.5)) for _ in range(3600)]

        activity = _activity(_rows(3600, step=1, altitude=altitudes))

        assert activity.elevation_gain == 0
        assert activity.elevation_loss == 0

    def test_a_computed_zero_on_a_flat_ride_is_stored_as_zero(self):
        activity = _activity(_rows(6, altitude=100.0))

        assert activity.elevation_gain == 0
        assert activity.elevation_loss == 0

    def test_an_altitude_stream_with_no_values_leaves_session_and_lap_elevation_none(self):
        lap = recording.Lap(start_time=_START, total_elapsed_time=50.0)
        payload = _assemble(_rows(6, heart_rate=140), laps=(lap,))

        assert payload.activity.elevation_gain is None
        assert payload.activity.elevation_loss is None
        assert not assembled.has(payload, "elevation")
        assert payload.components["laps"][0]["total_ascent"] is None
        assert payload.components["laps"][0]["total_descent"] is None


class TestDistance:
    def test_no_distance_data_leaves_distance_zero_and_pace_and_speeds_none(self):
        activity = _activity()

        assert activity.distance == 0
        assert activity.pace is None
        assert activity.average_speed is None
        assert activity.max_speed is None

    def test_missing_distance_falls_back_to_avg_speed_times_timer(self):
        activity = _activity(summary=_summary(avg_speed=1.495, total_timer_time=1890.0))

        assert activity.distance == round(1.495 * 1890.0)
        assert activity.pace > 0

    def test_missing_distance_falls_back_to_the_geodesic_length_of_the_track(self):
        # ~0.01 deg of latitude is about 1.1 km.
        lat = [40.0 + 0.002 * i for i in range(6)]
        activity = _activity(_rows(6, lat=lat, lon=-3.0))

        assert 1000 < activity.distance < 1200
        assert activity.pace > 0

    def test_the_session_distance_takes_precedence_over_the_fallbacks(self):
        activity = _activity(
            _rows(3, distance=[0.0, 100.0, 200.0]),
            summary=_summary(distance=5000.0, avg_speed=1.495, total_timer_time=1890.0),
        )

        assert activity.distance == 5000

    def test_the_last_distance_sample_comes_before_the_laps_and_the_track(self):
        lap = recording.Lap(start_time=_START, total_elapsed_time=20.0, total_distance=999.0)
        activity = _activity(_rows(3, distance=[0.0, 100.0, 200.0]), laps=(lap,))

        assert activity.distance == 200

    def test_the_sum_of_the_laps_comes_before_the_track(self):
        laps = (
            recording.Lap(start_time=_START, total_elapsed_time=20.0, total_distance=300.0),
            recording.Lap(start_time=_START + timedelta(seconds=20), total_elapsed_time=20.0, total_distance=400.0),
        )
        lat = [40.0 + 0.002 * i for i in range(6)]
        activity = _activity(_rows(6, lat=lat, lon=-3.0), laps=laps)

        assert activity.distance == 700


class TestLapElevation:
    def test_missing_lap_ascent_and_descent_are_computed_from_the_altitude_stream(self):
        # 1 Hz: 60 s climbing 1 m/s, then 60 s descending, long enough for the smoothing windows.
        altitudes = [100 + min(i, 120 - i) for i in range(121)]
        lap = recording.Lap(start_time=_START, total_elapsed_time=120.0)

        payload = _assemble(_rows(121, step=1, altitude=altitudes), laps=(lap,))

        assert payload.components["laps"][0]["total_ascent"] is not None
        assert payload.components["laps"][0]["total_ascent"] > 0
        assert payload.components["laps"][0]["total_descent"] is not None
        assert payload.components["laps"][0]["total_descent"] > 0

    def test_laps_without_ascent_partition_the_activity_gain_and_loss(self):
        # 1 Hz: 100 m up and 100 m down, cut into two laps at the top and a third of the way down.
        altitudes = [100 + min(i, 200 - i) for i in range(201)]
        laps = (
            recording.Lap(start_time=_START, total_elapsed_time=100.0),
            recording.Lap(start_time=_START + timedelta(seconds=100), total_elapsed_time=100.0),
        )

        payload = _assemble(_rows(201, step=1, altitude=altitudes), laps=laps)

        first, second = payload.components["laps"]
        # Each lap value is a rounded int, so the sums match the activity's within rounding.
        assert abs(first["total_ascent"] + second["total_ascent"] - payload.activity.elevation_gain) <= 1
        assert abs(first["total_descent"] + second["total_descent"] - payload.activity.elevation_loss) <= 1
        # The smoothing shaves the sharp peak by about 2.5 m and the hysteresis leaves under 3 m uncounted at each end.
        assert first["total_ascent"] == pytest.approx(100, abs=8)
        assert second["total_descent"] == pytest.approx(100, abs=8)

    def test_a_device_lap_ascent_wins_and_only_the_missing_field_is_filled(self):
        lap = recording.Lap(start_time=_START, total_elapsed_time=40.0, total_ascent=250)

        payload = _assemble(_rows(5, altitude=[100, 110, 120, 110, 100]), laps=(lap,))

        assert payload.components["laps"][0]["total_ascent"] == 250
        assert payload.components["laps"][0]["total_descent"] is not None

    def test_lap_elevation_stays_none_without_an_altitude_stream(self):
        lap = recording.Lap(start_time=_START, total_elapsed_time=80.0)

        payload = _assemble(laps=(lap,))

        assert payload.components["laps"][0]["total_ascent"] is None
        assert payload.components["laps"][0]["total_descent"] is None

    def test_a_flat_lap_stores_zero(self):
        lap = recording.Lap(start_time=_START, total_elapsed_time=50.0)

        payload = _assemble(_rows(6, altitude=100.0), laps=(lap,))

        assert payload.components["laps"][0]["total_ascent"] == 0
        assert payload.components["laps"][0]["total_descent"] == 0

    def test_a_lap_that_claims_past_the_next_laps_start_counts_only_its_own_samples(self):
        # 1 Hz: 100 m up then 100 m down; the first lap's elapsed time runs into the second lap, as its statistics
        # window already does not.
        altitudes = [100 + min(i, 200 - i) for i in range(201)]
        laps = (
            recording.Lap(start_time=_START, total_elapsed_time=180.0),
            recording.Lap(start_time=_START + timedelta(seconds=100), total_elapsed_time=100.0),
        )

        payload = _assemble(_rows(201, step=1, altitude=altitudes), laps=laps)

        first, second = payload.components["laps"]
        assert abs(first["total_descent"] + second["total_descent"] - payload.activity.elevation_loss) <= 1
        assert first["total_descent"] == pytest.approx(0, abs=3)


class TestDeviceLapsAsAutoLaps:
    """A device lap fills what it leaves out the way an automatic lap computes it."""

    def test_a_device_lap_without_a_device_speed_takes_its_maximum_from_the_positions(self):
        lap = recording.Lap(start_time=_START, total_elapsed_time=120.0)

        payload = _assemble(_track([3.0] * 120), laps=(lap,))

        assert payload.components["laps"][0]["enhanced_max_speed"] == pytest.approx(3.0, abs=0.1)

    def test_a_device_lap_without_a_distance_takes_it_from_the_samples(self):
        lap = recording.Lap(start_time=_START, total_elapsed_time=120.0)

        payload = _assemble(_track([3.0] * 120), laps=(lap,))

        assert payload.components["laps"][0]["total_distance"] == pytest.approx(360, abs=5)

    def test_a_device_lap_distance_wins(self):
        lap = recording.Lap(start_time=_START, total_elapsed_time=120.0, total_distance=400.0)

        payload = _assemble(_track([3.0] * 120), laps=(lap,))

        assert payload.components["laps"][0]["total_distance"] == 400.0

    def test_device_and_automatic_laps_both_start_at_a_utc_datetime(self):
        device = _assemble(_track([3.0] * 120), laps=(recording.Lap(start_time=_START, total_elapsed_time=120.0),))
        automatic = _assemble(_track([3.0] * 1200), summary=_NO_DEVICE_TIMES)

        for row in (device.components["laps"][0], automatic.components["laps"][0]):
            assert isinstance(row["start_time"], datetime)
            assert row["start_time"].utcoffset() == timedelta(0)


class TestLapSpeed:
    """A device lap's speed and pace: the device's speed, else distance over timer; a speed of 0 is missing."""

    @staticmethod
    def _lap(**fields):
        lap = recording.Lap(start_time=_START, total_elapsed_time=300.0, **fields)
        return _assemble(laps=(lap,)).components["laps"][0]

    def test_the_device_speed_gives_the_pace_as_its_reciprocal(self):
        lap = self._lap(avg_speed=4.0, max_speed=5.0)

        assert lap["enhanced_avg_speed"] == 4.0
        assert lap["enhanced_avg_pace"] == 1 / 4.0
        assert lap["enhanced_max_pace"] == 1 / 5.0

    def test_the_average_falls_back_to_distance_over_timer(self):
        lap = self._lap(total_distance=1000, total_timer_time=250)

        assert lap["enhanced_avg_speed"] == 4.0
        assert lap["enhanced_avg_pace"] == 1 / 4.0

    def test_no_speed_and_no_usable_distance_leaves_pace_unset(self):
        lap = self._lap(total_distance=0, total_timer_time=0)

        assert lap["enhanced_avg_speed"] is None
        assert lap["enhanced_avg_pace"] is None

    def test_a_speed_of_zero_is_stored_as_none(self):
        lap = self._lap(avg_speed=0.0, max_speed=0.0)

        assert lap["enhanced_avg_speed"] is None
        assert lap["enhanced_max_speed"] is None
        assert lap["enhanced_avg_pace"] is None
        assert lap["enhanced_max_pace"] is None


#: Metres in one degree of longitude on the equator, so a row's position encodes the distance walked.
_METRES_PER_DEGREE = 111_319.49


def _track(speeds: list[float], *, step: float = 1.0, **channels):
    """Build rows along the equator, each a ``step``-second hop at the speed given for it.

    Args:
        speeds: The speed in m/s of the hop that ends at each row after the first.
        step: Seconds between rows.
        **channels: Extra channels; a list is taken row by row, anything else is shared by every row.

    Returns:
        The rows; the first sits at the start with no hop.
    """
    rows, lon = [], 1.0
    for i in range(len(speeds) + 1):
        if i:
            lon += speeds[i - 1] * step / _METRES_PER_DEGREE
        extra = {key: (value[i] if isinstance(value, list) else value) for key, value in channels.items()}
        rows.append({"time": _START + timedelta(seconds=i * step), "lat": 0.0, "lon": lon, **extra})
    return rows


_NO_DEVICE_TIMES = recording.DeviceSummary()


class TestMovingTime:
    """Without a device timer the timer is the time spent moving at 0.5 m/s or more."""

    def test_standing_still_before_a_walk_is_not_moving_time(self):
        # 600 s of GPS jitter (0.1 m/s), then 60 s at 1.2 m/s; the gap-only rule counted all 660 s.
        rows = _track([0.1] * 600 + [1.2] * 60)

        activity = _activity(rows, sport="walking", summary=_NO_DEVICE_TIMES)

        assert activity.total_elapsed_time == 660
        assert activity.total_timer_time == pytest.approx(60.0)

    def test_walking_counts_every_second(self):
        activity = _activity(_track([1.2] * 600), sport="walking", summary=_NO_DEVICE_TIMES)

        assert activity.total_timer_time == pytest.approx(600.0)

    def test_a_stop_at_a_light_with_samples_running_is_not_moving_time(self):
        rows = _track([5.0] * 100 + [0.0] * 120 + [5.0] * 100)

        activity = _activity(rows, summary=_NO_DEVICE_TIMES)

        assert activity.total_elapsed_time == 320
        assert activity.total_timer_time == pytest.approx(200.0)

    def test_a_gap_over_the_pause_threshold_is_not_moving_time(self):
        rows = _track([5.0] * 60)
        rows += [{**row, "time": row["time"] + timedelta(seconds=400)} for row in _track([5.0] * 60)[1:]]

        activity = _activity(rows, summary=_NO_DEVICE_TIMES)

        assert activity.total_timer_time == pytest.approx(119.0, abs=1.0)

    def test_the_device_speed_decides_a_step_when_the_file_records_it(self):
        # Positions say the rider keeps moving; the device speed says the middle minute was a stop.
        rows = _track([5.0] * 180, speed=[5.0] * 60 + [0.0] * 60 + [5.0] * 61)

        activity = _activity(rows, summary=_NO_DEVICE_TIMES)

        assert activity.total_timer_time == pytest.approx(120.0)

    def test_the_device_timer_still_wins(self):
        rows = _track([0.1] * 600)

        activity = _activity(rows, summary=recording.DeviceSummary(total_timer_time=555.0))

        assert activity.total_timer_time == 555.0

    def test_a_session_with_neither_positions_nor_speed_keeps_the_gap_only_rule(self):
        rows = _rows(7, step=10, heart_rate=140)
        rows += [{**row, "time": row["time"] + timedelta(seconds=600)} for row in _rows(7, step=10, heart_rate=140)]

        activity = _activity(rows, summary=_NO_DEVICE_TIMES)

        assert activity.total_timer_time == pytest.approx(120.0)

    def test_average_speed_is_the_distance_over_the_moving_time(self):
        rows = _track([5.0] * 100 + [0.0] * 120 + [5.0] * 100)

        activity = _activity(rows, summary=_NO_DEVICE_TIMES)

        assert activity.average_speed == pytest.approx(5.0, rel=0.01)
        assert activity.pace is not None
        assert activity.average_speed == pytest.approx(1 / activity.pace)


class TestSpeedFromPositions:
    """A speed derived from positions is the distance over the real time step."""

    def test_a_subsecond_step_gives_its_real_speed(self):
        rows = _track([5.0] * 20, step=0.2)

        payload = _assemble(rows, summary=_NO_DEVICE_TIMES)

        speeds = assembled.values(payload, "speed")[1:]
        assert speeds == pytest.approx([5.0] * 20, rel=0.01)
        assert len(assembled.pace(payload)) == 20

    def test_pace_has_a_sample_only_where_the_speed_is_above_zero(self):
        payload = _assemble(_track([5.0] * 5 + [0.0] * 5), summary=_NO_DEVICE_TIMES)

        assert len(assembled.values(payload, "speed")) == 11
        assert len(assembled.pace(payload)) == 5


class TestMaxSpeed:
    """Without a device value the maximum speed is the best 5 s time-window mean."""

    @staticmethod
    def _spike_ride():
        speeds = [5.0] * 60
        speeds[29] = 15.0
        return speeds

    def test_a_one_second_spike_in_derived_speed_raises_the_maximum_to_seven(self):
        activity = _activity(_track(self._spike_ride()), summary=_NO_DEVICE_TIMES)

        # (15 + 4 x 5) / 5; the old 5-sample median reported 5.
        assert activity.max_speed == pytest.approx(7.0, rel=0.01)

    def test_a_one_second_spike_in_device_speed_raises_the_maximum_to_seven(self):
        device = [5.0, *self._spike_ride()]
        rows = _track(self._spike_ride(), speed=device)

        activity = _activity(rows, summary=_NO_DEVICE_TIMES)

        assert activity.max_speed == pytest.approx(7.0, rel=0.01)

    def test_at_five_second_sampling_one_sample_fills_the_window(self):
        rows = _track([5.0, 5.0, 9.0, 5.0, 5.0], step=5.0)

        activity = _activity(rows, summary=_NO_DEVICE_TIMES)

        assert activity.max_speed == pytest.approx(9.0, rel=0.01)

    def test_the_device_maximum_wins(self):
        activity = _activity(_track(self._spike_ride()), summary=recording.DeviceSummary(max_speed=9.0))

        assert activity.max_speed == 9.0

    def test_a_device_lap_without_a_maximum_takes_the_window_mean_of_its_samples(self):
        device = [5.0, *self._spike_ride()]
        lap = recording.Lap(start_time=_START, total_elapsed_time=60.0)

        payload = _assemble(_track(self._spike_ride(), speed=device), summary=_NO_DEVICE_TIMES, laps=(lap,))

        assert payload.components["laps"][0]["enhanced_max_speed"] == pytest.approx(7.0, rel=0.01)

    def test_a_device_lap_maximum_wins_over_the_samples(self):
        device = [5.0, *self._spike_ride()]
        lap = recording.Lap(start_time=_START, total_elapsed_time=60.0, max_speed=8.0)

        payload = _assemble(_track(self._spike_ride(), speed=device), summary=_NO_DEVICE_TIMES, laps=(lap,))

        assert payload.components["laps"][0]["enhanced_max_speed"] == 8.0

    def test_an_automatic_lap_takes_the_window_mean_of_its_derived_speeds(self):
        speeds = [5.0] * 400
        speeds[49] = 15.0
        one = session(_track(speeds), sport="cycling", summary=_NO_DEVICE_TIMES, start_time=_START)

        (payload,) = assemble_recording(make_recording(one), timezone=_OWNER_TZ, lap_distance_km=0.5)

        assert payload.components["laps"][0]["enhanced_max_speed"] == pytest.approx(7.0, rel=0.01)


class TestLapSwimPace:
    """Active time and pace of a pool swim from its split summaries and lengths."""

    @staticmethod
    def _swim(**fields):
        return _activity(sport="lap_swimming", summary=_summary(distance=100.0, total_timer_time=50.0), **fields)

    def test_a_split_summary_without_timer_time_adds_no_active_time(self):
        """A split summary that carries no timer time counts no seconds instead of failing the whole file."""
        activity = self._swim(
            split_summaries=(
                recording.SplitSummary(split_type="interval_active", total_timer_time=None),
                recording.SplitSummary(split_type="interval_active", total_timer_time=40.0),
            )
        )

        assert activity.total_timer_time == 40.0
        assert activity.pace == 0.4

    def test_a_rest_split_summary_adds_no_active_time(self):
        """fitdecode names a rest split ``interval_rest``; its seconds are rest, not working time."""
        activity = self._swim(
            split_summaries=(
                recording.SplitSummary(split_type="interval_active", total_timer_time=40.0),
                recording.SplitSummary(split_type="interval_rest", total_timer_time=10.0),
            )
        )

        assert activity.total_timer_time == 40.0
        assert activity.pace == 0.4

    @pytest.mark.parametrize(
        "untimed",
        [
            {"lengths": (recording.Length(length_type="active", total_timer_time=None),) * 2},
            {"split_summaries": (recording.SplitSummary(split_type="interval_active", total_timer_time=None),)},
        ],
        ids=["lengths", "split-summaries"],
    )
    def test_a_swim_whose_parts_carry_no_timer_time_is_active_for_its_session_timer(self, untimed):
        activity = self._swim(**untimed)

        assert (activity.total_timer_time, activity.pace) == (50.0, 0.5)

    def test_split_summaries_give_the_active_time_when_the_lengths_carry_none(self):
        activity = self._swim(
            lengths=(recording.Length(length_type="active", total_timer_time=None),),
            split_summaries=(recording.SplitSummary(split_type="interval_active", total_timer_time=40.0),),
        )

        assert (activity.total_timer_time, activity.pace) == (40.0, 0.4)

    def test_only_active_lengths_with_timer_time_count(self):
        activity = self._swim(
            lengths=(
                recording.Length(length_type="active", total_timer_time=25.0),
                recording.Length(length_type="active", total_timer_time=None),
                recording.Length(length_type="idle", total_timer_time=10.0),
                recording.Length(length_type="active", total_timer_time=15.0),
            )
        )

        assert activity.total_timer_time == 40.0
        assert activity.pace == 0.4


class TestSwimLengths:
    """The pool lengths of a lap swim, and the pool, the count and the stroke the activity keeps of them."""

    @staticmethod
    def _length(second: int = 0, **fields) -> recording.Length:
        values = {
            "start_time": _START + timedelta(seconds=second),
            "length_type": "active",
            "total_timer_time": 25.0,
            "total_strokes": 14,
            "swim_stroke": "freestyle",
        }
        return recording.Length(**{**values, **fields})

    @staticmethod
    def _swim(*lengths, sport="lap_swimming", summary=None, laps=()):
        summary = summary or _summary(distance=100.0, pool_length=25.0, pool_length_unit="metric")
        return _assemble(sport=sport, summary=summary, lengths=lengths, laps=laps)

    @staticmethod
    def _of(payload):
        swim = payload.activity
        return swim.pool_length, swim.pool_length_unit, swim.length_count, swim.swim_stroke

    def test_each_length_swum_is_kept_in_order_and_a_rest_is_not(self):
        payload = self._swim(
            self._length(0), self._length(25, length_type="idle", swim_stroke=None), self._length(40, total_strokes=16)
        )

        assert [
            (length.number, length.duration, length.strokes, length.swim_stroke)
            for length in payload.components["lengths"]
        ] == [(1, 25.0, 14, _STROKE.FREESTYLE), (2, 25.0, 16, _STROKE.FREESTYLE)]
        assert self._of(payload) == (25.0, activity_constants.PoolLengthUnit.METRES, 2, _STROKE.FREESTYLE)

    def test_a_length_is_in_the_lap_that_started_last_before_it(self):
        laps = tuple(
            recording.Lap(start_time=_START + timedelta(seconds=second), total_elapsed_time=20.0)
            for second in (10, 60, 90)
        )

        payload = self._swim(*(self._length(second) for second in (0, 10, 59, 60, 95)), laps=laps)

        assert [length.lap_number for length in payload.components["lengths"]] == [None, 1, 1, 2, 3]

    def test_without_laps_or_a_start_a_length_is_in_no_lap(self):
        lap = recording.Lap(start_time=_START, total_elapsed_time=20.0)

        assert self._swim(self._length()).components["lengths"][0].lap_number is None
        assert self._swim(self._length(start_time=None), laps=(lap,)).components["lengths"][0].lap_number is None

    def test_a_pool_in_yards_keeps_its_unit(self):
        summary = _summary(distance=100.0, pool_length=22.86, pool_length_unit="statute")

        assert self._of(self._swim(self._length(), summary=summary))[:2] == (
            22.86,
            activity_constants.PoolLengthUnit.YARDS,
        )

    def test_a_drill_counts_as_a_length_without_strokes_and_several_strokes_are_mixed(self):
        payload = self._swim(self._length(), self._length(25, swim_stroke="drill", total_strokes=None))

        assert payload.components["lengths"][1].strokes is None
        assert payload.activity.swim_stroke == _STROKE.MIXED

    def test_a_length_that_names_no_known_stroke_leaves_the_others_to_name_it(self):
        named = self._swim(self._length(), self._length(25, swim_stroke=None), self._length(50, swim_stroke="99"))
        unnamed = self._swim(self._length(swim_stroke=None))

        assert named.activity.swim_stroke == _STROKE.FREESTYLE
        assert unnamed.activity.swim_stroke is None

    def test_lengths_the_file_does_not_time_are_kept_but_not_counted(self):
        """The active time is then not theirs, so dividing it by their count would be wrong."""
        payload = self._swim(self._length(), self._length(25, total_timer_time=None))

        assert [length.duration for length in payload.components["lengths"]] == [25.0, None]
        assert payload.activity.length_count is None

    def test_a_swim_without_lengths_and_another_sport_have_none(self):
        without = self._swim(summary=_summary(distance=100.0))
        rowing = self._swim(self._length(), sport="rowing", summary=_summary(distance=100.0))

        for payload in (without, rowing):
            assert payload.components["lengths"] is None
            assert self._of(payload) == (None, None, None, None)


class TestFindTimezoneName:
    """A bare UTC offset does not identify a zone, so the answer must be honest.

    Scanning every known zone and returning the first match was a lottery (``+00:00`` could yield
    ``Africa/Abidjan``) and the winning name carried that zone's DST rules for every other date of the year.
    """

    _REF = datetime(2026, 6, 20, 8, 20, 3, tzinfo=UTC)

    def test_whole_hour_offset_maps_to_a_fixed_offset_zone(self):
        # POSIX sign inversion: Etc/GMT-9 is UTC+9.
        assert assembly._find_timezone_name(9 * 3600, self._REF) == "Etc/GMT-9"
        assert assembly._find_timezone_name(-5 * 3600, self._REF) == "Etc/GMT+5"

    def test_zero_offset_is_utc(self):
        assert assembly._find_timezone_name(0, self._REF) == "UTC"

    def test_result_is_deterministic(self):
        first = assembly._find_timezone_name(2 * 3600, self._REF)
        second = assembly._find_timezone_name(2 * 3600, self._REF)
        assert first == second

    def test_resolved_zone_reproduces_the_offset(self):
        name = assembly._find_timezone_name(9 * 3600, self._REF)
        assert self._REF.astimezone(ZoneInfo(name)).utcoffset().total_seconds() == 9 * 3600

    def test_half_hour_offset_falls_back_to_a_named_zone(self):
        # India (+05:30) has no Etc/GMT equivalent.
        name = assembly._find_timezone_name(5 * 3600 + 1800, self._REF)
        assert name is not None
        assert self._REF.astimezone(ZoneInfo(name)).utcoffset().total_seconds() == 5 * 3600 + 1800

    def test_impossible_offset_returns_none(self):
        assert assembly._find_timezone_name(1234, self._REF) is None


class TestPerSessionTimezone:
    """Each session of a multi-activity file resolves its own timezone."""

    def test_a_session_without_positions_does_not_inherit_the_previous_ones_zone(self):
        positioned = session(
            _rows(2, lat=[35.68, 35.69], lon=139.69), sport="running", start_time=_START, summary=_summary()
        )
        indoor = session(
            _rows(2, heart_rate=140), sport="running", start_time=_START + timedelta(hours=2), summary=_summary()
        )

        first, second = assemble_recording(make_recording(positioned, indoor), timezone="Europe/Madrid")

        assert first.activity.timezone == "Asia/Tokyo"
        assert second.activity.timezone == "Europe/Madrid"

    def test_an_unresolvable_offset_keeps_the_default(self):
        activity = _activity(rec_fields={"local_time_offset": 1234}, timezone="Europe/Madrid")

        assert activity.timezone == "Europe/Madrid"

    def test_a_virtual_activity_keeps_the_default_whatever_the_file_says(self):
        activity = _activity(
            _rows(2, lat=[35.68, 35.69], lon=139.69),
            sport="cycling",
            rec_fields={"local_time_offset": 9 * 3600},
            timezone="Europe/Madrid",
            summary=_summary(),
        )
        virtual = _activity(
            _rows(2, lat=[35.68, 35.69], lon=139.69),
            sport="virtual_ride",
            rec_fields={"local_time_offset": 9 * 3600},
            timezone="Europe/Madrid",
        )

        assert activity.timezone == "Asia/Tokyo"
        assert virtual.timezone == "Europe/Madrid"


class TestOwnerTimezoneFallback:
    """A GPS-less session falls back to the athlete's timezone, not the server's.

    Indoor rides, treadmill runs and pool swims carry no GPS track, so there is nothing in the file to resolve a zone
    from. Defaulting to the server's TZ stamped a US athlete's treadmill run with the host's European timezone, which
    then drove both its displayed start time and which day it was summarised into.
    """

    def test_uses_the_owner_timezone_when_the_session_has_no_gps(self):
        assert _activity(timezone="America/Los_Angeles").timezone == "America/Los_Angeles"

    def test_the_files_own_offset_still_wins_over_the_owner_timezone(self):
        """What the device recorded beats a profile default."""
        activity = _activity(rec_fields={"device_time_offset": 9 * 3600}, timezone="America/Los_Angeles")

        assert activity.timezone == "Etc/GMT-9"


class TestOffsetVersusAthleteTimezone:
    """A reported UTC offset is evidence of *where*, not of *which zone*.

    Turning it straight into a fixed-offset ``Etc/GMT+-H`` name is DST-free, so the same athlete's indoor rides would
    be stamped differently in winter and summer. When the offset agrees with their configured zone, that zone is the
    stable, DST-correct name for the same instant.
    """

    @staticmethod
    def _zone(offset_seconds: int, when: datetime, default: str) -> str:
        one = session([{"time": when}], sport="running", start_time=when, summary=_summary())
        rec = make_recording(one, device_time_offset=offset_seconds)
        (payload,) = assemble_recording(rec, timezone=default)
        return payload.activity.timezone

    def test_prefers_the_athlete_zone_when_the_offset_agrees(self):
        # Los Angeles is UTC-8 in January.
        zone = self._zone(-8 * 3600, datetime(2024, 1, 15, 17, 0, tzinfo=UTC), "America/Los_Angeles")

        assert zone == "America/Los_Angeles"

    def test_the_same_athlete_gets_the_same_zone_across_dst(self):
        """The whole point: winter and summer indoor rides agree."""
        winter = self._zone(-8 * 3600, datetime(2024, 1, 15, 17, 0, tzinfo=UTC), "America/Los_Angeles")
        # Los Angeles is UTC-7 in July, so the device reports a different offset.
        summer = self._zone(-7 * 3600, datetime(2024, 7, 15, 16, 0, tzinfo=UTC), "America/Los_Angeles")

        assert [winter, summer] == ["America/Los_Angeles", "America/Los_Angeles"]

    def test_falls_back_to_a_fixed_offset_when_the_athlete_was_travelling(self):
        """A mismatch means they were not at home; trust the device."""
        zone = self._zone(9 * 3600, datetime(2024, 1, 15, 0, 0, tzinfo=UTC), "America/Los_Angeles")

        assert zone == "Etc/GMT-9"

    def test_an_unusable_athlete_zone_does_not_break_resolution(self):
        zone = self._zone(9 * 3600, datetime(2024, 1, 15, 0, 0, tzinfo=UTC), "Not/AZone")

        assert zone == "Etc/GMT-9"


class TestActivityLocalTimestampOffset:
    """A GPS-less session resolves its timezone from the FIT activity message offset."""

    @staticmethod
    def _zone(local, device, default=_OWNER_TZ):
        return _activity(
            rec_fields={"local_time_offset": local, "device_time_offset": device}, timezone=default
        ).timezone

    def test_resolves_timezone_from_activity_offset(self):
        assert self._zone(2 * 3600, None) == "Etc/GMT-2"

    def test_activity_offset_takes_precedence_over_device_settings(self):
        assert self._zone(2 * 3600, 3600) == "Etc/GMT-2"

    def test_zero_activity_offset_resolves_to_utc_without_device_settings(self):
        assert self._zone(0, 0) == "UTC"

    def test_zero_activity_offset_yields_to_nonzero_device_settings(self):
        assert self._zone(0, 3600) == "Etc/GMT-1"

    def test_falls_back_to_device_settings_without_activity_offset(self):
        assert self._zone(None, 3600) == "Etc/GMT-1"

    def test_prefers_the_athlete_zone_when_the_activity_offset_agrees(self):
        # Paris is UTC+2 in June.
        assert self._zone(2 * 3600, None, "Europe/Paris") == "Europe/Paris"

    def test_gps_track_takes_precedence_over_activity_offset(self):
        activity = _activity(
            _rows(2, lat=[35.68, 35.69], lon=139.69), rec_fields={"local_time_offset": 2 * 3600}, summary=_summary()
        )

        assert activity.timezone == "Asia/Tokyo"


class TestName:
    """The activity name: the caller's, else the file's workout name, else the default."""

    def test_the_caller_name_wins_then_the_workout_name_then_the_default(self):
        one = session(_rows(2), summary=_summary(), start_time=_START)

        (named,) = assemble_recording(make_recording(one, name="Base"), name="Mine")
        (from_file,) = assemble_recording(make_recording(one, name="Base"))
        (default,) = assemble_recording(make_recording(one))

        assert named.activity.name == "Mine"
        assert from_file.activity.name == "Base"
        assert default.activity.name == "Workout"


def _timed_rows(steps: list[tuple[float, dict]]) -> list[dict]:
    """Build rows from ``(seconds from the start, channels)`` pairs, for unevenly sampled recordings."""
    return [{"time": _START + timedelta(seconds=seconds), **channels} for seconds, channels in steps]


def _smart_recording(channel: str, low: float, high: float) -> list[dict]:
    """Ten 1 s samples of ``low``, then ``high`` held for 10 s, then the closing sample."""
    steps = [(float(i), {channel: low}) for i in range(10)]
    return _timed_rows([*steps, (10.0, {channel: high}), (20.0, {channel: high})])


_NO_DEVICE_STATS = {
    "avg_heart_rate": None,
    "max_heart_rate": None,
    "avg_power": None,
    "max_power": None,
    "normalized_power": None,
    "avg_cadence": None,
    "max_cadence": None,
}


class TestTimeWeightedAverages:
    def test_heart_rate_average_weighs_each_sample_by_the_time_it_holds(self):
        activity = _activity(_smart_recording("heart_rate", 100, 200), summary=_summary(**_NO_DEVICE_STATS))

        # (10 * 100 + 10 * 200) / 20 = 150; the plain sample mean is 125.
        assert activity.average_hr == 150
        assert activity.max_hr == 200

    def test_power_average_weighs_each_sample_by_the_time_it_holds(self):
        activity = _activity(_smart_recording("power", 100, 200), summary=_summary(**_NO_DEVICE_STATS))

        assert activity.average_power == 150
        assert activity.max_power == 200

    def test_cadence_average_weighs_each_sample_by_the_time_it_holds(self):
        activity = _activity(
            _smart_recording("cadence", 60, 120), summary=_summary(**_NO_DEVICE_STATS), sport="cycling"
        )

        assert activity.average_cad == 90
        assert activity.max_cad == 120

    def test_a_gap_over_the_pause_threshold_weighs_only_the_threshold(self):
        steps = [(float(i), {"heart_rate": 100}) for i in range(10)]
        rows = _timed_rows([*steps, (9.0 + 600.0, {"heart_rate": 200}), (9.0 + 601.0, {"heart_rate": 200})])

        activity = _activity(rows, summary=_summary(**_NO_DEVICE_STATS))

        # The 600 s pause weighs the 15 s threshold: (24 * 100 + 1 * 200) / 25 = 104.
        assert activity.average_hr == 104

    def test_cadence_zeros_stay_in_the_stream_and_out_of_the_average(self):
        rows = _rows(5, step=1, cadence=[0, 60, 60, 0, 60])
        payload = _assemble(rows, sport="cycling", summary=_summary(**_NO_DEVICE_STATS))

        assert assembled.values(payload, "cadence") == [0, 60, 60, 0, 60]
        assert payload.activity.average_cad == 60
        assert payload.activity.max_cad == 60

    def test_power_zeros_count_in_the_average(self):
        rows = _rows(5, step=1, power=[0, 200, 200, 200, 200])

        activity = _activity(rows, summary=_summary(**_NO_DEVICE_STATS))

        # (0 + 200 + 200 + 200) / 4 = 150.
        assert activity.average_power == 150

    def test_a_session_of_only_zero_power_stores_zero_not_missing(self):
        rows = _rows(40, step=1, power=0)

        activity = _activity(rows, summary=_summary(**_NO_DEVICE_STATS))

        assert (activity.average_power, activity.max_power, activity.normalized_power) == (0, 0, 0)

    def test_a_lap_of_only_zero_power_stores_zero_not_missing(self):
        lap = recording.Lap(start_time=_START, total_elapsed_time=40.0)
        rows = _rows(40, step=1, power=0)

        payload = _assemble(rows, summary=_summary(**_NO_DEVICE_STATS), laps=(lap,))

        (row,) = payload.components["laps"]
        assert (row["avg_power"], row["max_power"], row["normalized_power"]) == (0, 0, 0)

    def test_a_ride_spent_coasting_has_a_cadence_maximum_of_zero(self):
        rows = _rows(5, step=1, cadence=0)

        activity = _activity(rows, sport="cycling", summary=_summary(**_NO_DEVICE_STATS))

        assert activity.max_cad == 0

    def test_a_device_power_max_is_kept_when_only_the_average_is_missing(self):
        rows = _rows(3, step=1, power=[100, 200, 300])

        activity = _activity(rows, summary=_summary(**{**_NO_DEVICE_STATS, "max_power": 450}))

        assert activity.average_power == 150
        assert activity.max_power == 450

    def test_a_device_cadence_max_is_kept_when_only_the_average_is_missing(self):
        rows = _rows(3, step=1, cadence=[80, 90, 100])

        activity = _activity(rows, sport="cycling", summary=_summary(**{**_NO_DEVICE_STATS, "max_cadence": 120}))

        assert activity.average_cad == 85
        assert activity.max_cad == 120

    def test_device_laps_are_filled_with_time_weighted_values(self):
        lap = recording.Lap(start_time=_START, total_elapsed_time=21.0)
        rows = _smart_recording("heart_rate", 100, 200)
        for row, power, cad in zip(rows, [100] * 10 + [200, 200], [0] * 10 + [90, 90], strict=True):
            row["power"], row["cadence"] = power, cad

        payload = _assemble(rows, sport="cycling", summary=_summary(**_NO_DEVICE_STATS), laps=(lap,))

        (row,) = payload.components["laps"]
        assert (row["avg_heart_rate"], row["max_heart_rate"]) == (150, 200)
        assert (row["avg_power"], row["max_power"]) == (150, 200)
        # The cadence zeros are left out of the average with their time: 90 is the only kept sample.
        assert (row["avg_cadence"], row["max_cadence"]) == (90, 90)


class TestLapElevationCost:
    """The altitude is smoothed once per session, however many laps it has."""

    @staticmethod
    def _parses(monkeypatch, build) -> int:
        calls = []
        original = activities_computation.smooth_elevation
        monkeypatch.setattr(
            activities_computation, "smooth_elevation", lambda *args: calls.append(None) or original(*args)
        )
        build()
        return len(calls)

    def test_auto_laps_do_not_reparse_the_stream_for_each_lap(self, monkeypatch):
        altitude = [100.0 + (i % 60) for i in range(1201)]

        def build(lap_km):
            rows = _track([3.0] * 1200, altitude=altitude)
            return lambda: assembled.assemble_recording(
                assembled.make_recording(assembled.session(rows, summary=_NO_DEVICE_TIMES)), lap_distance_km=lap_km
            )

        few = self._parses(monkeypatch, build(1.0))
        many = self._parses(monkeypatch, build(0.05))

        assert many == few == 1

    def test_device_laps_missing_their_ascent_do_not_reparse_the_stream_for_each_lap(self, monkeypatch):
        altitude = [100.0 + (i % 60) for i in range(1201)]

        def build(count):
            laps = tuple(
                recording.Lap(
                    start_time=_START + timedelta(seconds=i * (1200 // count)), total_elapsed_time=1200 // count
                )
                for i in range(count)
            )
            rows = _rows(1201, step=1, altitude=altitude)
            return lambda: _assemble(rows, laps=laps)

        few = self._parses(monkeypatch, build(4))
        many = self._parses(monkeypatch, build(100))

        assert many == few == 1


def _walk_stand_walk() -> list[dict]:
    """A positions-only 1 Hz walk at 1.4 m/s, a minute standing with 2 m of GPS jitter, and a walk on."""
    rng = np.random.default_rng(3)
    rows, metres = [], 0.0
    for second in range(181):
        walking = second < 60 or second >= 120
        if walking and second:
            metres += 1.4
        jitter = (0.0, 0.0) if walking else tuple(rng.uniform(-2.0, 2.0, 2))
        rows.append(
            {
                "time": _START + timedelta(seconds=second),
                "lat": jitter[0] / _METRES_PER_DEGREE,
                "lon": 1.0 + (metres + jitter[1]) / _METRES_PER_DEGREE,
            }
        )
    return rows


class TestMaxSpeedFromPositions:
    def test_gps_jitter_at_a_stop_does_not_set_the_activity_max_speed(self):
        activity = _activity(_walk_stand_walk(), sport="walking", summary=_NO_DEVICE_TIMES)

        assert 1.4 <= activity.max_speed <= 1.55

    def test_gps_jitter_at_a_stop_does_not_set_an_automatic_lap_max_speed(self):
        one = session(_walk_stand_walk(), sport="walking", summary=_NO_DEVICE_TIMES, start_time=_START)

        (payload,) = assemble_recording(make_recording(one), timezone=_OWNER_TZ, lap_distance_km=0.05)

        assert 1.4 <= max(lap["enhanced_max_speed"] or 0.0 for lap in payload.components["laps"]) <= 1.55

    def test_a_device_recorded_speed_keeps_its_own_maximum(self):
        rows = _track([1.4] * 120, speed=[1.4] * 60 + [3.0] * 61)

        activity = _activity(rows, sport="walking", summary=_NO_DEVICE_TIMES)

        assert activity.max_speed == pytest.approx(3.0)


class TestAutomaticLapsSumToTheActivityDistance:
    @staticmethod
    def _laps(rows, summary=_NO_DEVICE_TIMES, lap_km=0.5):
        one = session(rows, sport="cycling", summary=summary, start_time=_START)
        (payload,) = assemble_recording(make_recording(one), timezone=_OWNER_TZ, lap_distance_km=lap_km)
        return payload.activity, payload.components["laps"]

    def test_with_positions_only_the_laps_sum_to_the_moving_distance(self):
        activity, laps = self._laps(_track([3.3] * 1000))

        assert len(laps) > 2
        assert sum(lap["total_distance"] for lap in laps) == pytest.approx(activity.distance, abs=0.5)

    def test_with_a_device_total_and_no_distance_samples_the_laps_are_scaled_to_the_total(self):
        activity, laps = self._laps(_track([3.3] * 1000), recording.DeviceSummary(distance=3000.0))

        assert activity.distance == 3000
        assert sum(lap["total_distance"] for lap in laps) == pytest.approx(3000.0)
        assert all(lap["total_distance"] == pytest.approx(500.0, abs=3.0) for lap in laps[:-1])

    def test_with_distance_samples_the_laps_follow_the_device_distance(self):
        # The device odometer reads 90 % of the geodesic track.
        metres = [i * 3.3 * 0.9 for i in range(1001)]
        activity, laps = self._laps(_track([3.3] * 1000, distance=metres))

        assert activity.distance == round(metres[-1])
        assert sum(lap["total_distance"] for lap in laps) == pytest.approx(metres[-1])
        assert laps[0]["total_distance"] == pytest.approx(500.0, abs=3.0)

    def test_a_device_total_wins_over_the_distance_samples_and_the_laps_still_sum_to_it(self):
        metres = [i * 3.3 * 0.9 for i in range(1001)]
        activity, laps = self._laps(_track([3.3] * 1000, distance=metres), recording.DeviceSummary(distance=2900.0))

        assert activity.distance == 2900
        assert sum(lap["total_distance"] for lap in laps) == pytest.approx(2900.0)


class TestAStationaryRecording:
    @staticmethod
    def _stationary(jitter) -> dict:
        rows = [
            {
                "time": _START + timedelta(seconds=second),
                "lat": jitter(second)[0] / _METRES_PER_DEGREE,
                "lon": 1.0 + jitter(second)[1] / _METRES_PER_DEGREE,
            }
            for second in range(121)
        ]
        return _assemble(rows, sport="running", summary=_NO_DEVICE_TIMES)

    def test_a_fix_flipping_between_two_points_stores_no_distance_and_no_max_speed(self):
        payload = self._stationary(lambda second: (0.0, 2.0 if second % 2 else -2.0))

        assert payload.activity.distance == 0
        assert payload.activity.max_speed is None
        assert payload.components["laps"] == []

    # About 7 % of seeds drift 5 m apart within some 10 s window, which is a real 0.5 m/s displacement; these do not.
    @pytest.mark.parametrize("seed", [1, 2, 3, 4, 6])
    def test_random_gps_jitter_of_two_metres_stores_no_distance_and_no_max_speed(self, seed):
        rng = np.random.default_rng(seed)
        offsets = rng.uniform(-2.0, 2.0, (121, 2))

        payload = self._stationary(lambda second: (float(offsets[second][0]), float(offsets[second][1])))

        assert payload.activity.distance == 0
        assert payload.activity.max_speed is None
        assert payload.components["laps"] == []


class TestGeodesicPasses:
    """A session's step distances are measured once, whatever reads them."""

    def test_each_positioned_step_is_measured_once(self, monkeypatch):
        calls = []
        real = activities_computation.geodesic

        def counting(*args):
            calls.append(args)
            return real(*args)

        monkeypatch.setattr(activities_computation, "geodesic", counting)
        rows = [{"time": _START + timedelta(seconds=i), "lat": 38.0, "lon": -9.0 + i * 0.00005} for i in range(40)]

        payload = _assemble(rows, sport="running").activity

        assert payload.distance > 0
        assert len(calls) == 39


class TestOverlappingDeviceLaps:
    @staticmethod
    def _rows(count: int) -> list[dict]:
        return [{"time": _START + timedelta(seconds=i), "heart_rate": 100 + (i // 100) % 2 * 50} for i in range(count)]

    def test_a_lap_that_runs_past_the_next_laps_start_reads_only_its_own_samples(self):
        laps = (
            recording.Lap(start_time=_START, total_elapsed_time=1000.0),
            recording.Lap(start_time=_START + timedelta(seconds=100), total_elapsed_time=100.0),
        )
        recorded = session(self._rows(200), laps=laps)

        (payload,) = assemble_recording(make_recording(recorded))

        assert [lap["avg_heart_rate"] for lap in payload.components["laps"]] == [100, 150]

    def test_many_laps_that_each_span_the_whole_session_take_time_linear_in_the_samples(self):
        import time

        laps = tuple(
            recording.Lap(start_time=_START + timedelta(seconds=i * 10), total_elapsed_time=20_000.0)
            for i in range(400)
        )
        recorded = session(self._rows(20_000), laps=laps)

        started = time.perf_counter()
        (payload,) = assemble_recording(make_recording(recorded))
        elapsed = time.perf_counter() - started

        assert len(payload.components["laps"]) == 400
        assert elapsed < 4.0


class TestSessionDistanceFromLaps:
    """The laps' totals are the device's own, so they outrank a distance counter that restarts or starts late."""

    @staticmethod
    def _session(first_distance: float, restart_per_lap: bool):
        rows = [
            {
                "time": _START + timedelta(seconds=i),
                "distance": first_distance + (i % 100 if restart_per_lap else i) * 9.96,
            }
            for i in range(200)
        ]
        laps = (
            recording.Lap(start_time=_START, total_elapsed_time=100.0, total_distance=1000.0),
            recording.Lap(start_time=_START + timedelta(seconds=100), total_elapsed_time=100.0, total_distance=1000.0),
        )
        return session(rows, laps=laps)

    def test_a_distance_counter_that_restarts_each_lap_does_not_shorten_the_activity(self):
        (payload,) = assemble_recording(make_recording(self._session(0.0, True), fmt="tcx"))

        assert payload.activity.distance == 2000

    def test_a_distance_counter_that_starts_late_does_not_lengthen_the_activity(self):
        (payload,) = assemble_recording(make_recording(self._session(5000.0, False), fmt="tcx"))

        assert payload.activity.distance == 2000


class TestTcxDistanceWithoutLapTotals:
    """With no lap totals, a TCX distance is what the trackpoint counter advanced, wherever it started."""

    @staticmethod
    def _assembled(distances: list[float]):
        rows = [{"time": _START + timedelta(seconds=i), "distance": value} for i, value in enumerate(distances)]
        (payload,) = assemble_recording(make_recording(session(rows), fmt="tcx"))
        return payload

    def test_a_counter_that_starts_late_counts_from_its_first_value(self):
        payload = self._assembled([5000.0 + 10 * i for i in range(101)])

        assert payload.activity.distance == 1000
        assert sum(lap["total_distance"] for lap in payload.components["laps"]) == pytest.approx(1000)

    def test_a_counter_that_restarts_keeps_what_it_had_counted(self):
        payload = self._assembled([10.0 * i for i in range(51)] + [10.0 * i for i in range(51)])

        assert payload.activity.distance == 1000
