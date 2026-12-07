"""Tests for FIT activity file import utilities."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from tests._helpers.auth import MOCK_USER_ID

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_file_import.fit_frames as fit_frames
import modules.activities.activity_file_import.fit_parser as fit_parser
import modules.activities.computation as activities_computation

_SERVER_TZ = "UTC"


class _MockFrame:
    """Minimal mock of a fitdecode.FitDataMessage for parse_frame_session tests."""

    def __init__(self, **values):
        self._values = values

    def get_value(self, key, default=None):
        return self._values.get(key, default)


def _session_record(manufacturer, product=None) -> dict:
    """
    Build a minimal FIT session record for create_activity_objects.

    Args:
        manufacturer: Value placed in file_id["manufacturer"].
        product: Value placed in file_id["product"].

    Returns:
        Session record dict with the keys the builder reads.
    """
    start = datetime(2026, 6, 20, 8, 20, 3, tzinfo=UTC)
    end = datetime(2026, 6, 20, 9, 43, 29, tzinfo=UTC)
    return {
        "activity_name": "Workout",
        "time_offset": None,
        "is_lat_lon_set": False,
        "is_power_set": False,
        "lat_lon_waypoints": [],
        "ele_waypoints": [],
        "power_waypoints": [],
        "hr_waypoints": [],
        "vel_waypoints": [],
        "pace_waypoints": [],
        "cad_waypoints": [],
        "temp_waypoints": [],
        "laps": [],
        "sets": [],
        "workout_steps": [],
        "split_summary": [],
        "lengths": [],
        "file_id": {"manufacturer": manufacturer, "product": product},
        "session": {
            "activity_type": None,
            "first_waypoint_time": start,
            "last_waypoint_time": end,
            "distance": None,
            "total_elapsed_time": 5006.0,
            "total_timer_time": 5006.0,
            "city": None,
            "town": None,
            "country": None,
            "ele_gain": None,
            "ele_loss": None,
            "avg_speed": None,
            "max_speed": None,
            "avg_power": None,
            "max_power": None,
            "np": None,
            "avg_hr": 145,
            "max_hr": 177,
            "avg_cadence": None,
            "max_cadence": None,
            "workout_feeling": None,
            "workout_rpe": None,
            "calories": 934,
            "total_cycles": None,
        },
    }


class TestUtilsFit:
    """Test suite for FIT parser helper functions."""

    def test_create_activity_objects_stringifies_numeric_manufacturer(self):
        """Numeric FIT manufacturer ids are coerced to strings."""
        # Some devices (e.g. Amazfit/Zepp) report an unmapped numeric
        # manufacturer id rather than a name; the schema expects a string.
        activities = fit_parser.create_activity_objects(
            [_session_record(339)], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        assert len(activities) == 1
        assert activities[0]["activity"].tracker_manufacturer == "339"

    def test_create_activity_objects_keeps_none_manufacturer(self):
        """A missing manufacturer stays None instead of the string 'None'."""
        activities = fit_parser.create_activity_objects(
            [_session_record(None)], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        assert activities[0]["activity"].tracker_manufacturer is None

    def test_create_activity_objects_stringifies_numeric_model(self):
        """Numeric FIT product ids are coerced to strings."""
        activities = fit_parser.create_activity_objects(
            [_session_record(None, product=4567)], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        assert activities[0]["activity"].tracker_model == "4567"

    def test_create_activity_objects_keeps_none_model(self):
        """A missing product stays None instead of the string 'None'."""
        activities = fit_parser.create_activity_objects(
            [_session_record(None, product=None)], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        assert activities[0]["activity"].tracker_model is None

    def test_create_activity_objects_recomputes_hr_from_waypoints(self):
        """HR avg/max are recomputed from hr_waypoints, dropping zeros."""
        record = _session_record(None)
        # Populate hr_waypoints: one sensor-off zero, then real readings.
        record["hr_waypoints"] = [
            {"time": "2026-06-20T08:20:03", "hr": 0},
            {"time": "2026-06-20T08:20:10", "hr": 150},
            {"time": "2026-06-20T08:20:20", "hr": 160},
        ]
        # Stale device values that included the zero reading.
        record["session"]["avg_hr"] = 103
        record["session"]["max_hr"] = 160

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        # Zeros excluded: mean([150, 160]) = 155, max = 160.
        assert activity.average_hr == 155
        assert activity.max_hr == 160

    def test_create_activity_objects_computes_avg_speed_from_distance(self):
        """avg_speed falls back to distance/moving-time when omitted."""
        record = _session_record(None)
        # Device recorded distance and timer time but no session speed.
        record["session"]["distance"] = 10012.0
        record["session"]["total_timer_time"] = 5006.0
        record["session"]["avg_speed"] = None
        record["session"]["max_speed"] = None

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        # 10012 m / 5006 s = 2.0 m/s.
        assert activity.average_speed == 2.0

    def test_create_activity_objects_computes_speed_from_vel_waypoints(self):
        """max_speed falls back to GPS velocity waypoints when omitted."""
        record = _session_record(None)
        # No distance (indoor-style record) so only GPS speed is usable.
        record["session"]["avg_speed"] = None
        record["session"]["max_speed"] = None
        record["vel_waypoints"] = [
            {"time": "2026-06-20T08:20:03", "vel": 2.0},
            {"time": "2026-06-20T08:20:10", "vel": 4.0},
        ]

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        # mean([2, 4]) = 3.0, max = 4.0.
        assert activity.average_speed == 3.0
        assert activity.max_speed == 4.0

    def test_create_activity_objects_keeps_device_speed(self):
        """Device-provided session speed is used verbatim when present."""
        record = _session_record(None)
        record["session"]["distance"] = 10012.0
        record["session"]["avg_speed"] = 2.5
        record["session"]["max_speed"] = 6.0

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        assert activity.average_speed == 2.5
        assert activity.max_speed == 6.0

    def test_create_activity_objects_computes_cadence_from_waypoints(self):
        """avg/max cadence fall back to cad_waypoints when omitted."""
        record = _session_record(None)
        record["session"]["avg_cadence"] = None
        record["session"]["max_cadence"] = None
        record["cad_waypoints"] = [
            {"time": "2026-06-20T08:20:03", "cad": 80},
            {"time": "2026-06-20T08:20:10", "cad": 90},
        ]

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        # mean([80, 90]) = 85, max = 90.
        assert activity.average_cad == 85
        assert activity.max_cad == 90

    def test_create_activity_objects_keeps_device_cadence(self):
        """Device-provided session cadence is used verbatim when present."""
        record = _session_record(None)
        record["session"]["avg_cadence"] = 88
        record["session"]["max_cadence"] = 95
        record["cad_waypoints"] = [
            {"time": "2026-06-20T08:20:03", "cad": 80},
            {"time": "2026-06-20T08:20:10", "cad": 90},
        ]

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        assert activity.average_cad == 88
        assert activity.max_cad == 95

    def test_create_activity_objects_normalizes_running_cadence_to_spm(self):
        """Running FIT cadence (rpm + fractional) is doubled to spm across the
        activity, the per-record stream, and the laps."""
        record = _session_record(None)
        record["session"]["activity_type"] = "running"
        record["session"]["avg_cadence"] = 85
        record["session"]["max_cadence"] = 93
        record["session"]["avg_fractional_cadence"] = 0.328125
        record["session"]["max_fractional_cadence"] = 0.0
        record["cad_waypoints"] = [
            {"time": "2026-06-20T08:20:03", "cad": 84},
            {"time": "2026-06-20T08:20:10", "cad": 90},
        ]
        record["laps"] = [
            {
                "start_time": datetime(2026, 6, 20, 8, 20, 3, tzinfo=UTC),
                "avg_cadence": 84,
                "max_cadence": 88,
                "avg_fractional_cadence": 0.5,
                "max_fractional_cadence": 0.0,
            }
        ]

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        payload = activities_list[0]
        # (85 + 0.328125) * 2 = 170.66 -> 171 ; (93 + 0) * 2 = 186.
        assert payload["activity"].average_cad == 171
        assert payload["activity"].max_cad == 186
        assert [wp["cad"] for wp in payload["cad_waypoints"]] == [168, 180]
        # (84 + 0.5) * 2 = 169 ; (88 + 0) * 2 = 176.
        assert payload["laps"][0]["avg_cadence"] == 169
        assert payload["laps"][0]["max_cadence"] == 176
        # The fraction is folded into avg/max_cadence above.
        assert payload["laps"][0]["avg_fractional_cadence"] is None
        assert payload["laps"][0]["max_fractional_cadence"] is None

    def test_create_activity_objects_running_zero_cadence_falls_back_to_waypoints(self):
        """A zero session cadence counts as missing, so the stream is used before doubling."""
        record = _session_record(None)
        record["session"]["activity_type"] = "running"
        record["session"]["avg_cadence"] = 0
        record["session"]["max_cadence"] = 0
        record["cad_waypoints"] = [
            {"time": "2026-06-20T08:20:03", "cad": 84},
            {"time": "2026-06-20T08:20:10", "cad": 90},
        ]

        payload = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)[0]

        # mean([84, 90]) * 2 = 174 ; 90 * 2 = 180.
        assert payload["activity"].average_cad == 174
        assert payload["activity"].max_cad == 180

    def test_create_activity_objects_doubles_running_cadence_whatever_its_value(self):
        """FIT running cadence is per-leg by format, so every running type is doubled."""
        record = _session_record(None)
        record["session"]["activity_type"] = "treadmill"
        record["session"]["avg_cadence"] = 130
        record["session"]["max_cadence"] = 140
        record["cad_waypoints"] = [
            {"time": "2026-06-20T08:20:03", "cad": 128},
            {"time": "2026-06-20T08:20:10", "cad": None},
        ]

        payload = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)[0]

        assert payload["activity"].activity_type == "treadmill_run"
        assert payload["activity"].average_cad == 260
        assert payload["activity"].max_cad == 280
        assert [wp["cad"] for wp in payload["cad_waypoints"]] == [256, None]

    def test_create_activity_objects_doubles_running_max_without_avg(self):
        """A session with only max_cadence still has it doubled."""
        record = _session_record(None)
        record["session"]["activity_type"] = "running"
        record["session"]["max_cadence"] = 93

        activity = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)[0][
            "activity"
        ]

        assert activity.average_cad is None
        assert activity.max_cad == 186

    def test_create_activity_objects_rounds_stream_fallback_cadence(self):
        """Avg/max taken from the stream are rounded to integers for every sport."""
        record = _session_record(None)
        record["session"]["activity_type"] = "cycling"
        record["cad_waypoints"] = [
            {"time": "2026-06-20T08:20:03", "cad": 80},
            {"time": "2026-06-20T08:20:10", "cad": 85},
        ]

        activity = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)[0][
            "activity"
        ]

        assert activity.average_cad == 82
        assert activity.max_cad == 85

    def test_create_activity_objects_keeps_cycling_cadence_as_rpm(self):
        """Non-running cadence is stored verbatim (rpm), never doubled."""
        record = _session_record(None)
        record["session"]["activity_type"] = "cycling"
        record["session"]["avg_cadence"] = 88
        record["session"]["max_cadence"] = 110

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        assert activity.average_cad == 88
        assert activity.max_cad == 110

    def test_create_activity_objects_computes_elevation_from_waypoints(self):
        """Elevation gain/loss fall back to ele_waypoints when omitted."""
        record = _session_record(None)
        record["session"]["ele_gain"] = None
        record["session"]["ele_loss"] = None
        # Climb 100 -> 200, then descend to 100, long enough for the wider
        # smoothing windows to retain the trend.
        eles = list(range(100, 200, 2)) + list(range(200, 100, -2))
        record["ele_waypoints"] = [
            {"time": f"2026-06-20T08:{i // 6:02d}:{(i % 6) * 10:02d}", "ele": ele} for i, ele in enumerate(eles)
        ]

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        # Elevation increases overall then decreases, so both are set.
        assert activity.elevation_gain is not None
        assert activity.elevation_gain > 0
        assert activity.elevation_loss is not None
        assert activity.elevation_loss > 0

    def test_create_activity_objects_keeps_device_elevation(self):
        """Device-provided elevation gain/loss are used verbatim."""
        record = _session_record(None)
        record["session"]["ele_gain"] = 250
        record["session"]["ele_loss"] = 240
        record["ele_waypoints"] = [
            {"time": "2026-06-20T08:20:00", "ele": 100},
            {"time": "2026-06-20T08:20:10", "ele": 130},
        ]

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        assert activity.elevation_gain == 250
        assert activity.elevation_loss == 240

    def test_create_activity_objects_leaves_distance_zero_without_data(self):
        """No session distance, no GPS track, no avg_speed → distance/pace stay 0."""
        # Category A: an HR-only recording has nothing to derive distance from.
        activities_list = fit_parser.create_activity_objects(
            [_session_record(None)], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        assert activity.distance == 0
        assert activity.pace == 0

    def test_create_activity_objects_derives_distance_from_avg_speed(self):
        """Missing session distance falls back to avg_speed * total_timer_time."""
        record = _session_record(None)
        record["session"]["distance"] = None
        record["session"]["avg_speed"] = 1.495
        record["session"]["total_timer_time"] = 1890.0

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        assert activity.distance == round(1.495 * 1890.0)  # ~2826 m
        assert activity.pace > 0

    def test_create_activity_objects_derives_distance_from_gps_track(self):
        """Missing session distance falls back to geodesic sum over the GPS track."""
        record = _session_record(None)
        record["session"]["distance"] = None
        record["is_lat_lon_set"] = True
        record["lat_lon_waypoints"] = [
            {"time": datetime(2026, 6, 20, 8, 20, 3, tzinfo=UTC), "lat": 40.0, "lon": -3.0},
            {"time": datetime(2026, 6, 20, 8, 25, 3, tzinfo=UTC), "lat": 40.01, "lon": -3.0},
        ]

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        # ~0.01 deg of latitude ≈ 1.1 km.
        assert 1000 < activity.distance < 1200
        assert activity.pace > 0

    def test_session_distance_takes_precedence_over_fallbacks(self):
        """A real session distance is used as-is, ignoring the fallbacks."""
        record = _session_record(None)
        record["session"]["distance"] = 5000.0
        record["session"]["avg_speed"] = 1.495
        record["session"]["total_timer_time"] = 1890.0

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        assert activities_list[0]["activity"].distance == 5000

    def test_create_activity_objects_session_zero_elevation_persists(self):
        """A computed 0 m gain on a flat ride is stored as 0, not None."""
        record = _session_record(None)
        record["ele_waypoints"] = [{"time": f"2026-06-20T08:20:{i:02d}", "ele": 100.0} for i in range(0, 60, 10)]

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        assert activity.elevation_gain == 0
        assert activity.elevation_loss == 0

    def test_create_activity_objects_invalid_elevation_stays_none(self):
        """An altitude stream with no valid values leaves session and lap elevation None, not 0."""
        record = _session_record(None)
        record["ele_waypoints"] = [{"time": f"2026-06-20T08:20:{i:02d}", "ele": None} for i in range(0, 60, 10)]
        record["laps"] = [
            {
                "start_time": datetime(2026, 6, 20, 8, 20, 0, tzinfo=UTC),
                "total_elapsed_time": 50.0,
                "total_ascent": None,
                "total_descent": None,
            }
        ]

        activities_list = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        activity = activities_list[0]["activity"]
        assert activity.elevation_gain is None
        assert activity.elevation_loss is None
        assert record["laps"][0]["total_ascent"] is None
        assert record["laps"][0]["total_descent"] is None

    def test_create_activity_objects_fills_lap_elevation_from_waypoints(self):
        """Lap ascent/descent missing from the FIT lap frame are computed from the altitude record stream."""
        record = _session_record(None)
        # 1 Hz: 60 s climbing 1 m/s, then 60 s descending, long enough for the smoothing windows.
        start = datetime(2026, 6, 20, 8, 20, 0, tzinfo=UTC)
        record["ele_waypoints"] = [
            {"time": (start + timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%S"), "ele": 100 + min(i, 120 - i)}
            for i in range(121)
        ]
        record["laps"] = [
            {
                "start_time": start,
                "total_elapsed_time": 120.0,
                "total_ascent": None,
                "total_descent": None,
            }
        ]

        fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)

        lap = record["laps"][0]
        assert lap["total_ascent"] is not None
        assert lap["total_ascent"] > 0
        assert lap["total_descent"] is not None
        assert lap["total_descent"] > 0

    def test_create_activity_objects_keeps_device_lap_elevation(self):
        """Device-reported lap ascent wins; only the missing field is filled."""
        record = _session_record(None)
        record["ele_waypoints"] = [
            {"time": "2026-06-20T08:20:00", "ele": 100},
            {"time": "2026-06-20T08:20:10", "ele": 110},
            {"time": "2026-06-20T08:20:20", "ele": 120},
            {"time": "2026-06-20T08:20:30", "ele": 110},
            {"time": "2026-06-20T08:20:40", "ele": 100},
        ]
        record["laps"] = [
            {
                "start_time": datetime(2026, 6, 20, 8, 20, 0, tzinfo=UTC),
                "total_elapsed_time": 40.0,
                "total_ascent": 250,
                "total_descent": None,
            }
        ]

        fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)

        lap = record["laps"][0]
        assert lap["total_ascent"] == 250
        assert lap["total_descent"] is not None

    def test_create_activity_objects_lap_elevation_none_without_waypoints(self):
        """No altitude stream leaves lap ascent/descent None."""
        record = _session_record(None)
        record["laps"] = [
            {
                "start_time": datetime(2026, 6, 20, 8, 20, 0, tzinfo=UTC),
                "total_elapsed_time": 80.0,
                "total_ascent": None,
                "total_descent": None,
            }
        ]

        fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)

        lap = record["laps"][0]
        assert lap["total_ascent"] is None
        assert lap["total_descent"] is None

    def test_create_activity_objects_flat_lap_elevation_stores_zero(self):
        """A flat lap window computes to 0, stored as 0 rather than None."""
        record = _session_record(None)
        record["ele_waypoints"] = [{"time": f"2026-06-20T08:20:{i:02d}", "ele": 100.0} for i in range(0, 60, 10)]
        record["laps"] = [
            {
                "start_time": datetime(2026, 6, 20, 8, 20, 0, tzinfo=UTC),
                "total_elapsed_time": 50.0,
                "total_ascent": None,
                "total_descent": None,
            }
        ]

        fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)

        lap = record["laps"][0]
        assert lap["total_ascent"] == 0
        assert lap["total_descent"] == 0


class TestParseFrameSession:
    """Tests for parse_frame_session sub_sport → activity_type resolution."""

    def _frame(self, sport="running", sub_sport=None, **overrides):
        values = {
            "sport": sport,
            "sub_sport": sub_sport,
            "start_time": datetime(2026, 6, 20, 8, 0, 0, tzinfo=UTC),
            "total_elapsed_time": 3600.0,
            "total_timer_time": 3600.0,
        }
        values.update(overrides)
        return _MockFrame(**values)

    def _activity_type(self, **kwargs):
        """Call parse_frame_session and return only the activity_type (index 2)."""
        return fit_frames.parse_frame_session(self._frame(**kwargs))[2]

    # ── running sub_sports ──────────────────────────────────────────────

    def test_running_virtual_activity_returns_virtual_run(self):
        """virtual_activity under running (Zwift Run) is a Virtual run, not a Run."""
        activity_type = self._activity_type(sport="running", sub_sport="virtual_activity")
        virtual_run_id = activity_constants.ActivityType.VIRTUAL_RUN.stored
        assert activity_constants.define_activity_type(activity_type) == virtual_run_id

    # ── cycling sub_sports ──────────────────────────────────────────────

    def test_cycling_indoor_cycling_returns_indoor_cycling(self):
        """indoor_cycling sub_sport is NOT flattened — reaches ACTIVITY_NAME_TO_ID."""
        assert self._activity_type(sport="cycling", sub_sport="indoor_cycling") == "indoor_cycling"

    def test_cycling_virtual_activity_returns_virtual_ride(self):
        """virtual_activity is explicitly renamed to virtual_ride."""
        assert self._activity_type(sport="cycling", sub_sport="virtual_activity") == "virtual_ride"

    def test_cycling_commuting_returns_commuting_ride(self):
        """commuting is explicitly renamed to commuting_ride."""
        assert self._activity_type(sport="cycling", sub_sport="commuting") == "commuting_ride"

    def test_cycling_mixed_surface_returns_mixed_surface_ride(self):
        """mixed_surface is explicitly renamed to mixed_surface_ride."""
        assert self._activity_type(sport="cycling", sub_sport="mixed_surface") == "mixed_surface_ride"

    def test_cycling_generic_sub_sport_returns_cycling(self):
        """generic sub_sport is ignored — falls back to sport."""
        assert self._activity_type(sport="cycling", sub_sport="generic") == "cycling"

    def test_cycling_no_sub_sport_returns_cycling(self):
        """No sub_sport returns bare sport value."""
        assert self._activity_type(sport="cycling", sub_sport=None) == "cycling"

    # ── running sub_sports ──────────────────────────────────────────────

    def test_running_indoor_running_returns_indoor_running(self):
        """indoor_running sub_sport falls through to sub_sport assignment."""
        assert self._activity_type(sport="running", sub_sport="indoor_running") == "indoor_running"

    def test_running_generic_sub_sport_returns_running(self):
        """generic sub_sport is ignored — falls back to sport."""
        assert self._activity_type(sport="running", sub_sport="generic") == "running"

    def test_running_treadmill_returns_treadmill(self):
        """treadmill sub_sport falls through to sub_sport assignment."""
        assert self._activity_type(sport="running", sub_sport="treadmill") == "treadmill"

    # ── other sub_sports ────────────────────────────────────────────────

    def test_generic_with_breathing_returns_hiit(self):
        """generic sport + breathing sub_sport → hiit."""
        assert self._activity_type(sport="generic", sub_sport="breathing") == "hiit"

    def test_unknown_sub_sport_falls_back_to_sport(self):
        """Unmapped sub_sport keeps the original sport value instead of overwriting it."""
        assert self._activity_type(sport="running", sub_sport="ultramarathon") == "running"

    def test_running_street_sub_sport_returns_running(self):
        """street sub_sport (regression for #866) keeps the original sport value."""
        assert self._activity_type(sport="running", sub_sport="street") == "running"

    # ── sub_sports shared by several sports ─────────────────────────────

    def test_running_trail_returns_trail(self):
        """trail under running is a trail run."""
        assert self._activity_type(sport="running", sub_sport="trail") == "trail"

    def test_hiking_trail_returns_hiking(self):
        """trail under hiking (Suunto writes it for hikes) stays a hike, not a trail run."""
        assert self._activity_type(sport="hiking", sub_sport="trail") == "hiking"

    def test_hiking_mountain_returns_hiking(self):
        """mountain under hiking stays a hike, not an MTB ride."""
        assert self._activity_type(sport="hiking", sub_sport="mountain") == "hiking"

    def test_running_road_returns_running(self):
        """road under running stays a run, not a ride."""
        assert self._activity_type(sport="running", sub_sport="road") == "running"

    def test_walking_trail_returns_walking(self):
        """trail under walking stays a walk, not a trail run."""
        assert self._activity_type(sport="walking", sub_sport="trail") == "walking"

    def test_cycling_mountain_returns_mountain(self):
        """mountain under cycling is an MTB ride."""
        assert self._activity_type(sport="cycling", sub_sport="mountain") == "mountain"

    def test_swimming_open_water_returns_open_water(self):
        """open_water under swimming is an open water swim."""
        assert self._activity_type(sport="swimming", sub_sport="open_water") == "open_water"

    def test_training_yoga_returns_yoga(self):
        """A sport with no Endurain type of its own still takes the sub_sport's type."""
        assert self._activity_type(sport="training", sub_sport="yoga") == "yoga"

    def test_unnamed_sport_takes_sub_sport(self):
        """A numeric sport (no profile name) still takes a known sub_sport's type."""
        assert self._activity_type(sport=70, sub_sport="trail") == "trail"

    def test_sport_of_no_sport_group_takes_sub_sport(self):
        """A sport whose type belongs to no sport still takes the sub_sport's type."""
        assert self._activity_type(sport="tennis", sub_sport="pickleball") == "pickleball"

    def test_zero_workout_rpe_is_unset(self):
        """Polar writes workout_rpe=0 when no RPE was entered (#820); it is imported as None."""
        assert fit_frames.parse_frame_session(self._frame(workout_rpe=0))[20] is None


class TestFindTimezoneName:
    """A bare UTC offset does not identify a zone, so the answer must be honest.

    Scanning ``available_timezones()`` and returning the first match was a lottery
    (``+00:00`` could yield ``Africa/Abidjan``) and the winning name carried that
    zone's DST rules for every other date of the year.
    """

    _REF = datetime(2026, 6, 20, 8, 20, 3, tzinfo=UTC)

    def test_whole_hour_offset_maps_to_a_fixed_offset_zone(self):
        # POSIX sign inversion: Etc/GMT-9 is UTC+9.
        assert fit_frames.find_timezone_name(9 * 3600, self._REF) == "Etc/GMT-9"
        assert fit_frames.find_timezone_name(-5 * 3600, self._REF) == "Etc/GMT+5"

    def test_zero_offset_is_utc(self):
        assert fit_frames.find_timezone_name(0, self._REF) == "UTC"

    def test_result_is_deterministic(self):
        first = fit_frames.find_timezone_name(2 * 3600, self._REF)
        second = fit_frames.find_timezone_name(2 * 3600, self._REF)
        assert first == second

    def test_resolved_zone_reproduces_the_offset(self):
        from zoneinfo import ZoneInfo

        name = fit_frames.find_timezone_name(9 * 3600, self._REF)
        assert self._REF.astimezone(ZoneInfo(name)).utcoffset().total_seconds() == 9 * 3600

    def test_half_hour_offset_falls_back_to_a_named_zone(self):
        from zoneinfo import ZoneInfo

        # India (+05:30) has no Etc/GMT equivalent.
        name = fit_frames.find_timezone_name(5 * 3600 + 1800, self._REF)
        assert name is not None
        assert self._REF.astimezone(ZoneInfo(name)).utcoffset().total_seconds() == 5 * 3600 + 1800

    def test_impossible_offset_returns_none(self):
        assert fit_frames.find_timezone_name(1234, self._REF) is None


class TestPerSessionTimezone:
    """Each session in a multi-activity .fit resolves its own timezone."""

    def test_session_without_offset_does_not_inherit_the_previous_one(self):
        import core.config as core_config

        with_offset = _session_record("garmin")
        with_offset["time_offset"] = 9 * 3600
        without_offset = _session_record("garmin")

        activities = fit_parser.create_activity_objects(
            [with_offset, without_offset], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ
        )

        assert activities[0]["activity"].timezone == "Etc/GMT-9"
        # Previously this inherited "Etc/GMT-9" from the session before it.
        assert activities[1]["activity"].timezone == core_config.settings.TZ

    def test_unresolvable_offset_keeps_the_server_default(self):
        import core.config as core_config

        record = _session_record("garmin")
        record["time_offset"] = 1234  # no zone has this offset

        activities = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)

        assert activities[0]["activity"].timezone == core_config.settings.TZ


class TestOwnerTimezoneFallback:
    """A GPS-less session falls back to the athlete's timezone, not the server's.

    Indoor rides, treadmill runs and pool swims carry no GPS track, so there is
    nothing in the file to resolve a zone from. Defaulting to the server's TZ
    stamped a US athlete's treadmill run with the host's European timezone, which
    then drove both its displayed start time and which day it was summarised into.
    """

    def test_uses_the_owner_timezone_when_the_session_has_no_gps(self):
        record = _session_record("garmin")

        activities = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone="America/Los_Angeles"
        )

        assert activities[0]["activity"].timezone == "America/Los_Angeles"

    def test_the_files_own_offset_still_wins_over_the_owner_timezone(self):
        """What the device recorded beats a profile default."""
        record = _session_record("garmin")
        record["time_offset"] = 9 * 3600

        activities = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone="America/Los_Angeles"
        )

        assert activities[0]["activity"].timezone == "Etc/GMT-9"


class TestOffsetVersusAthleteTimezone:
    """A reported UTC offset is evidence of *where*, not of *which zone*.

    Turning it straight into a fixed-offset ``Etc/GMT+-H`` name is DST-free, so
    the same athlete's indoor rides would be stamped differently in winter and
    summer. When the offset agrees with their configured zone, that zone is the
    stable, DST-correct name for the same instant.
    """

    @staticmethod
    def _record(offset_seconds: int, when: datetime) -> dict:
        record = _session_record("garmin")
        record["time_offset"] = offset_seconds
        record["session"]["first_waypoint_time"] = when
        record["session"]["last_waypoint_time"] = when
        return record

    def test_prefers_the_athlete_zone_when_the_offset_agrees(self):
        # Los Angeles is UTC-8 in January.
        record = self._record(-8 * 3600, datetime(2024, 1, 15, 17, 0, tzinfo=UTC))

        activities = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone="America/Los_Angeles"
        )

        assert activities[0]["activity"].timezone == "America/Los_Angeles"

    def test_same_athlete_gets_the_same_zone_across_dst(self):
        """The whole point: winter and summer indoor rides agree."""
        winter = self._record(-8 * 3600, datetime(2024, 1, 15, 17, 0, tzinfo=UTC))
        # Los Angeles is UTC-7 in July, so the device reports a different offset.
        summer = self._record(-7 * 3600, datetime(2024, 7, 15, 16, 0, tzinfo=UTC))

        activities = fit_parser.create_activity_objects(
            [winter, summer], user_id=MOCK_USER_ID, default_timezone="America/Los_Angeles"
        )

        zones = [a["activity"].timezone for a in activities]
        assert zones == ["America/Los_Angeles", "America/Los_Angeles"]

    def test_falls_back_to_a_fixed_offset_when_the_athlete_was_travelling(self):
        """A mismatch means they were not at home; trust the device."""
        record = self._record(9 * 3600, datetime(2024, 1, 15, 0, 0, tzinfo=UTC))

        activities = fit_parser.create_activity_objects(
            [record], user_id=MOCK_USER_ID, default_timezone="America/Los_Angeles"
        )

        assert activities[0]["activity"].timezone == "Etc/GMT-9"

    def test_uses_a_fixed_offset_when_the_athlete_has_no_zone(self):
        record = self._record(9 * 3600, datetime(2024, 1, 15, 0, 0, tzinfo=UTC))

        activities = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=None)

        assert activities[0]["activity"].timezone == "Etc/GMT-9"

    def test_an_unusable_athlete_zone_does_not_break_resolution(self):
        record = self._record(9 * 3600, datetime(2024, 1, 15, 0, 0, tzinfo=UTC))

        activities = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone="Not/AZone")

        assert activities[0]["activity"].timezone == "Etc/GMT-9"


class _RaisingFrame:
    """Frame whose get_value always raises KeyError (unknown field)."""

    def get_value(self, key):
        raise KeyError(key)


class TestGetValueFromFrame:
    """Tests for get_value_from_frame's None/zero/KeyError handling."""

    def test_genuine_zero_survives(self):
        """A real 0 (e.g. 0 m ascent) is returned, not replaced by the default."""
        frame = _MockFrame(total_ascent=0)
        assert fit_frames.get_value_from_frame(frame, "total_ascent", 99) == 0

    def test_none_falls_back_to_default(self):
        """A missing/None value falls back to the provided default."""
        frame = _MockFrame(total_ascent=None)
        assert fit_frames.get_value_from_frame(frame, "total_ascent", 99) == 99

    def test_present_value_returned(self):
        """A present truthy value is returned unchanged."""
        frame = _MockFrame(avg_power=210)
        assert fit_frames.get_value_from_frame(frame, "avg_power") == 210

    def test_keyerror_falls_back_to_default(self):
        """An unknown field (KeyError) falls back to the default."""
        assert fit_frames.get_value_from_frame(_RaisingFrame(), "missing", "d") == "d"


class TestParseFrameRecordCadence:
    """parse_frame_record folds fractional_cadence into the record cadence."""

    @staticmethod
    def _cadence(**values):
        return fit_frames.parse_frame_record(_MockFrame(**values))[5]

    def test_folds_the_fraction(self):
        assert self._cadence(cadence=85, fractional_cadence=0.5) == 85.5

    def test_keeps_cadence_without_a_fraction(self):
        assert self._cadence(cadence=85) == 85

    def test_missing_cadence_stays_none(self):
        assert self._cadence(fractional_cadence=0.5) is None

    def test_running_stream_doubles_the_folded_fraction(self):
        waypoints = activities_computation.double_cadence_waypoints(
            [{"time": "t0", "cad": self._cadence(cadence=85, fractional_cadence=0.5)}]
        )
        assert waypoints == [{"time": "t0", "cad": 171}]


class TestParseFrameLap:
    """Tests for parse_frame_lap speed/pace derivation."""

    def test_uses_enhanced_avg_speed_when_present(self):
        """Enhanced speed is preferred; pace is its reciprocal."""
        lap = fit_frames.parse_frame_lap(_MockFrame(enhanced_avg_speed=4.0, enhanced_max_speed=5.0))
        assert lap["enhanced_avg_speed"] == 4.0
        assert lap["enhanced_avg_pace"] == 1 / 4.0
        assert lap["enhanced_max_pace"] == 1 / 5.0

    def test_falls_back_to_legacy_avg_speed(self):
        """When enhanced speed is absent, legacy avg_speed/max_speed are used."""
        lap = fit_frames.parse_frame_lap(_MockFrame(avg_speed=2.5, max_speed=5.0))
        assert lap["enhanced_avg_speed"] == 2.5
        assert lap["enhanced_avg_pace"] == 1 / 2.5
        assert lap["enhanced_max_speed"] == 5.0
        assert lap["enhanced_max_pace"] == 1 / 5.0

    def test_derives_avg_speed_from_distance_and_time(self):
        """With no speed field, average speed is derived from distance/time."""
        lap = fit_frames.parse_frame_lap(_MockFrame(total_distance=1000, total_timer_time=250))
        assert lap["enhanced_avg_speed"] == 4.0
        assert lap["enhanced_avg_pace"] == 1 / 4.0

    def test_no_pace_without_speed_or_distance(self):
        """No speed and no usable distance/time leaves pace unset."""
        lap = fit_frames.parse_frame_lap(_MockFrame(total_distance=0, total_timer_time=0))
        assert lap["enhanced_avg_speed"] is None
        assert lap.get("enhanced_avg_pace") is None


class TestCalculatePace:
    """Active time and pace of a pool swim from its split summaries."""

    def test_split_summary_without_timer_time_adds_no_active_time(self):
        """A split summary that carries no timer time counts no seconds instead of failing the whole file."""
        split_summary = [
            {"split_type": "interval_active", "total_timer_time": None},
            {"split_type": "interval_active", "total_timer_time": 40.0},
        ]

        assert fit_frames.calculate_pace(100.0, 50.0, "lap_swimming", split_summary, []) == (40.0, 0.4)

    def test_rest_split_summary_adds_no_active_time(self):
        """fitdecode names a rest split ``interval_rest``; its seconds are rest, not working time."""
        split_summary = [
            {"split_type": "interval_active", "total_timer_time": 40.0},
            {"split_type": "interval_rest", "total_timer_time": 10.0},
        ]

        assert fit_frames.calculate_pace(100.0, 50.0, "lap_swimming", split_summary, []) == (40.0, 0.4)


class TestActivityLocalTimestampOffset:
    """A GPS-less session resolves its timezone from the FIT activity message offset."""

    def test_resolves_timezone_from_activity_offset(self):
        record = _session_record("garmin")
        record["activity_time_offset"] = 2 * 3600

        activities = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)

        assert activities[0]["activity"].timezone == "Etc/GMT-2"

    def test_activity_offset_takes_precedence_over_device_settings(self):
        record = _session_record("garmin")
        record["activity_time_offset"] = 2 * 3600
        record["time_offset"] = 3600

        activities = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)

        assert activities[0]["activity"].timezone == "Etc/GMT-2"

    def test_zero_activity_offset_resolves_to_utc_without_device_settings(self):
        record = _session_record("garmin")
        record["activity_time_offset"] = 0
        record["time_offset"] = 0

        activities = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)

        assert activities[0]["activity"].timezone == "UTC"

    def test_zero_activity_offset_yields_to_nonzero_device_settings(self):
        record = _session_record("garmin")
        record["activity_time_offset"] = 0
        record["time_offset"] = 3600

        activities = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)

        assert activities[0]["activity"].timezone == "Etc/GMT-1"

    def test_falls_back_to_device_settings_without_activity_offset(self):
        record = _session_record("garmin")
        record["activity_time_offset"] = None
        record["time_offset"] = 3600

        activities = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)

        assert activities[0]["activity"].timezone == "Etc/GMT-1"

    def test_prefers_the_athlete_zone_when_the_activity_offset_agrees(self):
        # Paris is UTC+2 in June.
        record = _session_record("garmin")
        record["activity_time_offset"] = 2 * 3600

        activities = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone="Europe/Paris")

        assert activities[0]["activity"].timezone == "Europe/Paris"

    def test_gps_track_takes_precedence_over_activity_offset(self, monkeypatch):
        record = _session_record("garmin")
        record["activity_time_offset"] = 2 * 3600
        record["is_lat_lon_set"] = True
        record["lat_lon_waypoints"] = [
            {"time": datetime(2026, 6, 20, 8, 20, 3, tzinfo=UTC), "lat": 35.68, "lon": 139.69},
        ]
        monkeypatch.setattr(
            fit_parser.activity_file_import_parser_utils,
            "resolve_timezone_from_lat_lon",
            lambda lat, lon, fallback: "Asia/Tokyo",
        )

        activities = fit_parser.create_activity_objects([record], user_id=MOCK_USER_ID, default_timezone=_SERVER_TZ)

        assert activities[0]["activity"].timezone == "Asia/Tokyo"

    def test_activity_frame_sets_parse_state_offset(self):
        frame = _RawFrame(timestamp=1_000_000, local_timestamp=1_007_200)
        frame.name = "activity"
        state = fit_parser.FitParseState()

        fit_parser._dispatch_data_message(frame, state, None)

        assert state.activity_time_offset == 7200
        assert state.to_payload()["activity_time_offset"] == 7200


class _RawFrame:
    """Frame exposing get_raw_value, mimicking fitdecode raw field access."""

    def __init__(self, **values):
        self._values = values

    def get_raw_value(self, key):
        if key not in self._values:
            raise KeyError(key)
        return self._values[key]


class TestParseFrameActivity:
    """parse_frame_activity derives the UTC offset from local_timestamp - timestamp."""

    def test_returns_positive_offset(self):
        frame = _RawFrame(timestamp=1_000_000, local_timestamp=1_007_200)
        assert fit_frames.parse_frame_activity(frame) == 7200

    def test_returns_negative_offset(self):
        frame = _RawFrame(timestamp=1_000_000, local_timestamp=982_000)
        assert fit_frames.parse_frame_activity(frame) == -18_000

    def test_none_when_local_timestamp_missing(self):
        assert fit_frames.parse_frame_activity(_RawFrame(timestamp=1_000_000)) is None

    def test_none_when_timestamp_missing(self):
        assert fit_frames.parse_frame_activity(_RawFrame(local_timestamp=1_000_000)) is None

    def test_none_when_offset_beyond_utc_plus_14(self):
        frame = _RawFrame(timestamp=1_000_000, local_timestamp=1_000_000 + 15 * 3600)
        assert fit_frames.parse_frame_activity(frame) is None

    def test_none_when_offset_beyond_utc_minus_12(self):
        frame = _RawFrame(timestamp=1_000_000, local_timestamp=1_000_000 - 13 * 3600)
        assert fit_frames.parse_frame_activity(frame) is None

    def test_accepts_utc_plus_14_boundary(self):
        frame = _RawFrame(timestamp=1_000_000, local_timestamp=1_000_000 + 14 * 3600)
        assert fit_frames.parse_frame_activity(frame) == 14 * 3600


class TestMalformedFitFile:
    """A file that is not a valid FIT is the uploader's fault, so retrying the job cannot help."""

    def test_garbage_is_rejected_as_invalid_input(self, tmp_path):
        path = tmp_path / "bad.fit"
        path.write_bytes(b"\x00" * 40)

        with pytest.raises(core_exceptions.InvalidInputError):
            fit_parser.parse_fit_file(str(path))

    def test_a_file_that_cannot_be_opened_stays_a_processing_error(self, tmp_path):
        with pytest.raises(core_exceptions.ProcessingError):
            fit_parser.parse_fit_file(str(tmp_path / "missing.fit"))

    def test_a_file_the_parser_chokes_on_is_rejected_as_invalid_input(self, tmp_path):
        """The same bytes fail the same way every time, so retrying such a file is wasted work."""
        path = tmp_path / "odd.fit"
        path.write_bytes(b"\x00" * 40)

        with (
            patch.object(fit_parser.fitdecode, "FitReader", side_effect=KeyError("field")),
            pytest.raises(core_exceptions.InvalidInputError),
        ):
            fit_parser.parse_fit_file(str(path))


class _ExerciseTitleFrame:
    """Frame exposing both get_value and get_raw_value over one field dict, like fitdecode."""

    name = "exercise_title"

    def __init__(self, **values):
        self._values = values

    def get_value(self, key):
        return self._values.get(key)

    def get_raw_value(self, key):
        return self._values.get(key)


class TestParseFrameExerciseTitle:
    """parse_frame_exercise_title returns a title only when the step name and both codes are present."""

    def test_normal_frame_returns_title(self):
        frame = _ExerciseTitleFrame(wkt_step_name="Bench Press", exercise_category=0, exercise_name=5)
        title = fit_frames.parse_frame_exercise_title(frame)
        assert title.wkt_step_name == "Bench Press"
        assert title.exercise_category == 0
        assert title.exercise_name == 5

    def test_missing_name_returns_none(self):
        frame = _ExerciseTitleFrame(exercise_category=1, exercise_name=2)
        assert fit_frames.parse_frame_exercise_title(frame) is None

    def test_blank_name_returns_none(self):
        frame = _ExerciseTitleFrame(wkt_step_name="   ", exercise_category=1, exercise_name=2)
        assert fit_frames.parse_frame_exercise_title(frame) is None

    def test_missing_category_returns_none(self):
        frame = _ExerciseTitleFrame(wkt_step_name="Press", exercise_name=2)
        assert fit_frames.parse_frame_exercise_title(frame) is None

    def test_missing_exercise_name_returns_none(self):
        frame = _ExerciseTitleFrame(wkt_step_name="Press", exercise_category=1)
        assert fit_frames.parse_frame_exercise_title(frame) is None

    def test_category_zero_with_name_keeps_zero(self):
        frame = _ExerciseTitleFrame(wkt_step_name="Press", exercise_category=0, exercise_name=7)
        title = fit_frames.parse_frame_exercise_title(frame)
        assert title.exercise_category == 0
        assert title.exercise_name == 7


class TestParseFrameWorkoutStep:
    """parse_frame_workout_step keeps the FIT exercise codes so the step resolves its exercise title."""

    def test_exercise_name_zero_keeps_zero(self):
        frame = _ExerciseTitleFrame(duration_type="reps", exercise_category=28, exercise_name=0)
        step = fit_frames.parse_frame_workout_step(frame)
        assert step.exercise_category == 28
        assert step.exercise_name == 0

    def test_missing_exercise_name_is_none(self):
        frame = _ExerciseTitleFrame(duration_type="reps", exercise_category=28)
        assert fit_frames.parse_frame_workout_step(frame).exercise_name is None


class TestExerciseTitleDispatch:
    """_dispatch_data_message keeps only the exercise titles that parse to a value."""

    def test_unnamed_title_frame_is_not_appended(self):
        state = fit_parser.FitParseState()
        fit_parser._dispatch_data_message(_ExerciseTitleFrame(exercise_category=1, exercise_name=2), state, None)
        assert state.exercises_titles == []

    def test_named_title_frame_is_appended(self):
        state = fit_parser.FitParseState()
        frame = _ExerciseTitleFrame(wkt_step_name="Press", exercise_category=1, exercise_name=2)
        fit_parser._dispatch_data_message(frame, state, None)
        assert len(state.exercises_titles) == 1
        assert state.exercises_titles[0].wkt_step_name == "Press"
